"""Identity HTTP surface: the ``AuthDeps`` every module builds on, ``/me``, and
the Clerk webhook."""

# No ``from __future__ import annotations`` here: FastAPI must evaluate the
# dependency aliases defined inside the router factories at definition time.

import logging
from collections.abc import Callable
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Request
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from app.kernel.api_keys import ApiKeysOutlet, KeyIdentity  # pack:api-keys
from app.kernel.authorization import Access
from app.kernel.errors import (
    AuthenticationError,
    ForbiddenError,
    NotFoundError,  # pack:mcp
)
from app.kernel.http.agent_tools import AgentAuth, AgentIdentity, AgentTokenVerifier  # pack:mcp
from app.kernel.http.api_keys import key_identity, reading_only  # pack:api-keys
from app.kernel.http.app import bearer_token
from app.kernel.http.auth import AuthDeps, recording_request, requires
from app.kernel.http.schemas import WebhookAck, errors
from app.kernel.request_context import bind_tenant
from app.kernel.tenancy import TenantContext, VerifiedIdentity
from app.modules.identity.ports import IdentityVerifier
from app.modules.identity.service import ContextResolver, IdentitySyncService

logger = logging.getLogger(__name__)


class Me(BaseModel):
    user_id: UUID


def _bound(ctx: TenantContext) -> TenantContext:
    """Puts the internal user and organization IDs, not the identity provider's, on this request's logs (OBS-04)."""
    bind_tenant(ctx.user_id, ctx.org_id)
    return ctx


def build_auth(
    verifier: IdentityVerifier,
    resolver: ContextResolver,
    *,
    allow_actor_sessions: bool = False,
    keys: ApiKeysOutlet | None = None,  # pack:api-keys
) -> AuthDeps:
    def authenticate(request: Request, _recording: Annotated[None, Depends(recording_request)]) -> VerifiedIdentity:
        """Verify the bearer token. Cookies are deliberately not accepted (API-04).

        A session someone else started (an impersonation) has a valid token, so refusing it is a
        decision about the caller, not about the token: 403, not 401 (the web would send the user
        to sign in again, into a session that is still active).

        It depends on ``recording_request``, so what the request does is recorded before any context is resolved
        for it, wherever the route resolves it (TEN-02).
        """
        token = bearer_token(request.headers.get("authorization", ""))
        if token is None:
            raise AuthenticationError()
        identity = verifier.verify(token)
        if identity.actor_external_id is not None:
            if not allow_actor_sessions:
                logger.warning("actor_session_refused")
                raise ForbiddenError("Sessions started by someone else are not enabled for this application.")
            # The audit log names the actor too; this line ties the request ID to it (ADM-01).
            logger.info("actor_session", extra={"actor_external_id": identity.actor_external_id})
        return identity

    signed_in: Callable[..., Any] = authenticate
    # pack:api-keys:start
    if keys is not None:  # keys are on: a key of this app signs its request in here (KEY-02), in its turn
        outlet = keys

        async def key_or_session(
            request: Request, _recording: Annotated[None, Depends(recording_request)]
        ) -> VerifiedIdentity:
            """``authenticate``, or a key's sign-in: the session verifier never sees a key, and no session token,
            which always holds a ".", is taken for one."""
            token = bearer_token(request.headers.get("authorization", ""))
            if token is not None and outlet.claims(token):
                return await key_identity(outlet, request, token)
            return await run_in_threadpool(authenticate, request, None)

        signed_in = reading_only(key_or_session)  # what a key signs in runs read-only (KEY-03)
    # pack:api-keys:end
    Identity = Annotated[VerifiedIdentity, Depends(signed_in)]

    def personal(identity: Identity) -> TenantContext:
        # pack:api-keys:start
        if isinstance(identity, KeyIdentity):
            return _bound(identity.context_for(None))
        # pack:api-keys:end
        return _bound(resolver.personal(identity))

    def organization(
        identity: Identity,
        org_id: Annotated[str, Path(min_length=1, max_length=80, description="Clerk organization ID")],
    ) -> TenantContext:
        # pack:api-keys:start
        if isinstance(identity, KeyIdentity):
            return _bound(identity.context_for(org_id))
        # pack:api-keys:end
        return _bound(resolver.organization(identity, org_id))

    return AuthDeps(authenticate=signed_in, personal=personal, organization=organization)


# pack:mcp:start
def build_agent_auth(
    verifier: AgentTokenVerifier, resolver: ContextResolver, *, allow_actor_sessions: bool = False
) -> AgentAuth:
    """The authentication of the MCP endpoint (DEC-016): OAuth access tokens Clerk issued for its resource."""

    def authenticate(request: Request, _recording: Annotated[None, Depends(recording_request)]) -> AgentIdentity:
        """Verify the bearer access token: the Authorization header only, as for sessions (API-04).

        A token for a session someone else started (``act``) gets 403 unless impersonation is enabled, the rule for
        sessions (ADM-03). It depends on ``recording_request``, as ``build_auth``'s does (TEN-02).
        """
        token = bearer_token(request.headers.get("authorization", ""))
        if token is None:
            raise AuthenticationError()
        agent = verifier.verify(token)
        actor = agent.identity.actor_external_id
        if actor is not None:
            if not allow_actor_sessions:
                logger.warning("actor_session_refused")
                raise ForbiddenError("Sessions started by someone else are not enabled for this application.")
            # The audit log names the actor too; this line ties the request ID to it (ADM-01).
            logger.info("actor_session", extra={"actor_external_id": actor})
        return agent

    def personal(agent: AgentIdentity) -> TenantContext:
        return _bound(resolver.personal(agent.identity))

    def organization(agent: AgentIdentity, org_id: str) -> TenantContext:
        # An organization the user did not let this client act in is answered as one that does not exist (TEN-05).
        # The MCP dispatcher checks this first; this is the second layer, so no caller can widen the grant.
        if org_id not in agent.granted_org_ids:
            raise NotFoundError()
        return _bound(resolver.organization(agent.identity, org_id))

    return AgentAuth(authenticate=authenticate, personal=personal, organization=organization)


# pack:mcp:end
def build_account_router(auth: AuthDeps, request_transaction: Any) -> APIRouter:
    # Authenticate first: a bad token is rejected before it takes an admission place.
    router = APIRouter(
        tags=["account"],
        dependencies=[Depends(auth.authenticate), Depends(request_transaction, scope="function")],
        responses=errors(401, 403, 503),
    )
    Personal = Annotated[TenantContext, Depends(auth.personal)]

    @router.get("/me", response_model=Me, dependencies=[requires(Access.OWN_ACCOUNT)])
    def get_me(ctx: Personal) -> Me:
        """The signed-in user's ID in this API."""
        return Me(user_id=ctx.user_id)

    return router


def build_webhook_router(sync: IdentitySyncService) -> APIRouter:
    """Authenticated by signature on the raw body, not by session (SEC-13)."""
    router = APIRouter(tags=["webhooks"])

    @router.post(
        "/webhooks/clerk",
        response_model=WebhookAck,
        responses=errors(400, 503),
        # The handler reads the raw bytes, which the signature covers, so FastAPI sees no body to document.
        openapi_extra={
            "requestBody": {
                "description": "A Clerk event. Its Svix signature headers sign these exact bytes.",
                "required": True,
                "content": {"application/json": {"schema": {"type": "object", "additionalProperties": True}}},
            }
        },
    )
    async def receive_clerk_webhook(request: Request) -> WebhookAck:
        """Receive a Clerk event, authenticated by its Svix signature headers over the raw body (no session)."""
        payload = await request.body()
        status = await run_in_threadpool(sync.handle_webhook, payload, dict(request.headers))
        return WebhookAck(received=True, status=status.value)

    return router
