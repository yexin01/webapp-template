"""Identity HTTP surface: the ``AuthDeps`` every module builds on, ``/me``, and
the Clerk webhook."""

# No ``from __future__ import annotations`` here: FastAPI must evaluate the
# dependency aliases defined inside the router factories at definition time.

import logging
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Path, Request
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from app.kernel.access_keys import AccessKeys, VerifiedKey
from app.kernel.authorization import Access
from app.kernel.errors import (
    AuthenticationError,
    ForbiddenError,
    NotFoundError,  # pack:mcp
    RateLimitedError,
)
from app.kernel.http.agent_tools import AgentAuth, AgentIdentity, AgentTokenVerifier  # pack:mcp
from app.kernel.http.app import bearer_token
from app.kernel.http.auth import AuthDeps, admit_key, recording_request, requires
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
    keys: AccessKeys,
    key_turns: Callable[[], AbstractAsyncContextManager[None]],
    *,
    allow_actor_sessions: bool = False,
) -> AuthDeps:
    async def looked_up(request: Request) -> VerifiedKey | None:
        """What is known of the key a request came with; None for any other token. A key is looked up in the database
        before anyone is known, so only so many are at once (``key_turns``) and the rest wait without a thread."""
        token = bearer_token(request.headers.get("authorization", ""))
        if token is None or not keys.recognizes(token):
            return None
        async with key_turns():
            return await run_in_threadpool(keys.verify, token)

    def authenticate(
        request: Request,
        _recording: Annotated[None, Depends(recording_request)],
        asked: Annotated[VerifiedKey | None, Depends(looked_up)] = None,
    ) -> VerifiedIdentity:
        """Verify the bearer token. Cookies are deliberately not accepted (API-04).

        A token written as a key is goes to ``keys``, and the route's declaration then says whether it takes one
        (``admit_key``); every other token is a session token.

        A session someone else started (an impersonation) has a valid token, so refusing it is a
        decision about the caller, not about the token: 403, not 401 (the web would send the user
        to sign in again, into a session that is still active).

        It depends on ``recording_request``, so what the request does is recorded before any context is resolved
        for it, wherever the route resolves it (TEN-02).
        """
        token = bearer_token(request.headers.get("authorization", ""))
        if token is None:
            raise AuthenticationError()
        if keys.recognizes(token):
            verified = asked or keys.verify(token)  # it has counted the request
            identity = verified.identity
            if (key := identity.key) is None:  # a contract broken: never admitted as a session would be
                raise AuthenticationError()
            # The key's ID ties the request ID, and with it any audit entry, to the key that was used.
            logger.info("key_request", extra={"key_id": str(key.key_id)})
            # A route that refuses the key says so whatever the count, so only an operation that takes keys can answer
            # a key with 429.
            admit_key(request, key)
            if verified.retry_after_seconds is not None:
                raise RateLimitedError(retry_after_seconds=verified.retry_after_seconds)
            return identity
        identity = verifier.verify(token)
        if identity.actor_external_id is not None:
            if not allow_actor_sessions:
                logger.warning("actor_session_refused")
                raise ForbiddenError("Sessions started by someone else are not enabled for this application.")
            # The audit log names the actor too; this line ties the request ID to it (ADM-01).
            logger.info("actor_session", extra={"actor_external_id": identity.actor_external_id})
        return identity

    Identity = Annotated[VerifiedIdentity, Depends(authenticate)]

    def personal(identity: Identity) -> TenantContext:
        return _bound(resolver.personal(identity))

    def organization(
        identity: Identity,
        org_id: Annotated[str, Path(min_length=1, max_length=80, description="Clerk organization ID")],
    ) -> TenantContext:
        return _bound(resolver.organization(identity, org_id))

    def key_context(identity: Identity) -> TenantContext:
        """The context of the request's key, its membership verified as for a session (TEN-07)."""
        if identity.key is None:
            raise ForbiddenError("Only a key can ask about itself. Send the key in place of the session token.")
        if (org_id := identity.key.external_org_id) is None:
            return _bound(resolver.personal(identity))
        return _bound(resolver.organization(identity, org_id))

    return AuthDeps(authenticate=authenticate, personal=personal, organization=organization, key_context=key_context)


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
