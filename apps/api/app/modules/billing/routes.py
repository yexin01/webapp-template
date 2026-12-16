"""Billing HTTP surface: status and entitlement reads, checkout and the customer
portal, a Pro-gated example, and the Stripe webhook."""

# No ``from __future__ import annotations`` here: FastAPI must evaluate the
# dependency aliases defined inside the router factories at definition time.

from datetime import datetime
from typing import Annotated, Any, Literal

import anyio
from anyio.lowlevel import RunVar
from fastapi import APIRouter, Depends, Header, Request
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from app.kernel.authorization import Access
from app.kernel.errors import DependencyUnavailableError
from app.kernel.http.auth import AuthDeps, requires
from app.kernel.http.schemas import StrictInput, WebhookAck, errors
from app.kernel.ports import Clock
from app.kernel.tenancy import TenantContext
from app.modules.billing.domain import (
    BILLING_MANAGE,
    PRO_FEATURE_USE,
    PRO_INSIGHT,
    BillingState,
    BillingSummary,
    CheckoutBlock,
    Plan,
    PlanKey,
)
from app.modules.billing.service import BillingService

# A sync: each user's syncs are limited. It declares no 409: the one ConflictError below it (``link_customer``, which
# ``BillingService._adopt_customer`` calls) needs the caller's customer replaced meanwhile, which happens only to a
# customer Stripe deleted or lost, and adoption reads such a customer as no one's or cannot read it. The reads answer
# only their router's 401, 403 and 503 (and 404 in an organization).
ERRORS = errors(401, 403, 429, 503)
# Checkout and the portal can also be refused as a bad request (a key the service rejects, a customer Stripe lost).
REFUSABLE_ERRORS = errors(400, 401, 403, 409, 429, 503)


class BillingStatus(BaseModel):
    plan: Plan
    state: BillingState
    plan_key: PlanKey | None
    current_period_end: datetime | None
    cancels_at: datetime | None
    available_plans: list[Literal[PlanKey.PRO_MONTHLY, PlanKey.PRO_YEARLY]]
    # Why a new checkout is refused (DEC-013), or null when starting one is allowed. The UI offers
    # Upgrade only when this is null, and plan management otherwise.
    checkout_blocked: CheckoutBlock | None


class CheckoutRequest(StrictInput):
    plan: Literal[PlanKey.PRO_MONTHLY, PlanKey.PRO_YEARLY]


class Redirect(BaseModel):
    url: str


class Entitlement(BaseModel):
    plan: Plan
    context: Literal["personal", "organization"]


class ProInsight(BaseModel):
    message: str
    generated_at: datetime


def _status(billing: BillingService, summary: BillingSummary) -> BillingStatus:
    return BillingStatus(
        plan=summary.plan,
        state=summary.state,
        plan_key=summary.plan_key,
        current_period_end=summary.current_period_end,
        cancels_at=summary.cancels_at,
        checkout_blocked=summary.checkout_block,
        available_plans=[k for k in (PlanKey.PRO_MONTHLY, PlanKey.PRO_YEARLY) if billing.has_price(k)],
    )


def build_read_router(billing: BillingService, clock: Clock, auth: AuthDeps, request_transaction: Any) -> APIRouter:
    """Database-only reads: one request-scoped transaction each."""
    # The token is verified before the request takes an admission place (KDB-2).
    router = APIRouter(
        dependencies=[Depends(auth.authenticate), Depends(request_transaction, scope="function")],
        responses=errors(401, 403, 503),
    )
    Personal = Annotated[TenantContext, Depends(auth.personal)]
    Organization = Annotated[TenantContext, Depends(auth.organization)]

    @router.get(
        "/entitlement", response_model=Entitlement, tags=["account"], dependencies=[requires(Access.OWN_ACCOUNT)]
    )
    def get_entitlement(ctx: Personal) -> Entitlement:
        """The caller's plan, in the personal context."""
        return Entitlement(plan=billing.entitlement(ctx).plan, context="personal")

    @router.get(
        "/orgs/{org_id}/entitlement",
        response_model=Entitlement,
        responses=errors(404),
        tags=["account"],
        dependencies=[requires(Access.ANY_MEMBER)],
    )
    def get_org_entitlement(ctx: Organization) -> Entitlement:
        """The caller's plan in an organization the caller belongs to: the caller's own subscription decides."""
        return Entitlement(plan=billing.entitlement(ctx).plan, context="organization")

    @router.get(
        "/billing/status", response_model=BillingStatus, tags=["billing"], dependencies=[requires(BILLING_MANAGE)]
    )
    def get_billing_status(ctx: Personal) -> BillingStatus:
        """The caller's subscription: plan, state, period, and whether a new checkout is allowed."""
        return _status(billing, billing.summary(ctx))

    @router.get("/pro/insight", response_model=ProInsight, tags=["billing"], dependencies=[requires(PRO_FEATURE_USE)])
    def get_pro_insight(ctx: Personal) -> ProInsight:
        """An example of a Pro feature: 403 `ENTITLEMENT_REQUIRED` for a caller without the Pro plan."""
        billing.require_feature(ctx, PRO_INSIGHT)
        return ProInsight(message="This content is only available on the Pro plan.", generated_at=clock.now())

    @router.get(
        "/orgs/{org_id}/pro/insight",
        response_model=ProInsight,
        responses=errors(404),
        tags=["billing"],
        dependencies=[requires(PRO_FEATURE_USE)],
    )
    def get_org_pro_insight(ctx: Organization) -> ProInsight:
        """The example Pro feature in an organization the caller belongs to."""
        # The caller's own subscription decides, as in the personal context (DEC-002, ADR-0002).
        billing.require_feature(ctx, PRO_INSIGHT)
        return ProInsight(message="This content is only available on the Pro plan.", generated_at=clock.now())

    return router


def build_action_router(billing: BillingService, auth: AuthDeps) -> APIRouter:
    """Checkout and portal call Stripe, so they use short explicit transactions."""
    router = APIRouter(tags=["billing"])
    Personal = Annotated[TenantContext, Depends(auth.personal)]

    @router.post(
        "/billing/checkout",
        response_model=Redirect,
        responses=REFUSABLE_ERRORS,
        dependencies=[requires(BILLING_MANAGE)],
    )
    def start_checkout(
        body: CheckoutRequest,
        ctx: Personal,
        idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=8, max_length=64)],
    ) -> Redirect:
        """Start a Stripe Checkout session for a Pro plan and return its URL."""
        return Redirect(url=billing.start_checkout(ctx, PlanKey(body.plan), idempotency_key))

    @router.post(
        "/billing/portal",
        response_model=Redirect,
        responses=REFUSABLE_ERRORS,
        dependencies=[requires(BILLING_MANAGE)],
    )
    def open_billing_portal(ctx: Personal) -> Redirect:
        """Open a Stripe customer portal session and return its URL."""
        return Redirect(url=billing.open_portal(ctx))

    @router.post(
        "/billing/sync", response_model=BillingStatus, responses=ERRORS, dependencies=[requires(BILLING_MANAGE)]
    )
    def sync_billing(ctx: Personal) -> BillingStatus:
        """Re-read the caller's own subscriptions from Stripe, then return the status. Takes no input (BILL-02)."""
        return _status(billing, billing.sync_from_stripe(ctx))

    return router


def build_webhook_router(billing: BillingService) -> APIRouter:
    """Authenticated by signature on the raw body, not by session (SEC-13)."""
    router = APIRouter(tags=["webhooks"])
    # One admission gate per event loop: a burst of deliveries waits here, holding no
    # threadpool thread, for one of the synchronization slots (BILL-10).
    gates: RunVar[anyio.Semaphore] = RunVar(f"billing_webhook_gate_{id(billing)}")

    def gate() -> anyio.Semaphore:
        try:
            return gates.get()
        except LookupError:
            created = anyio.Semaphore(billing.sync_slots)
            gates.set(created)
            return created

    @router.post(
        "/webhooks/stripe",
        response_model=WebhookAck,
        responses=errors(400, 503),
        # The handler reads the raw bytes, which the signature covers, so FastAPI sees no body to document.
        openapi_extra={
            "requestBody": {
                "description": "A Stripe event. The `Stripe-Signature` header signs these exact bytes.",
                "required": True,
                "content": {"application/json": {"schema": {"type": "object", "additionalProperties": True}}},
            }
        },
    )
    async def receive_stripe_webhook(request: Request) -> WebhookAck:
        """Receive a Stripe event, authenticated by its `Stripe-Signature` header over the raw body (no session)."""
        payload = await request.body()  # unmodified bytes, as Stripe signed them
        # Verified first, so forged requests get 400 at once and never queue for a slot.
        event = await run_in_threadpool(billing.verify_webhook, payload, request.headers.get("stripe-signature"))
        if not billing.requires_sync(event):
            status = await run_in_threadpool(billing.process_webhook, event)
            return WebhookAck(received=True, status=status.value)
        admission = gate()
        admitted = False
        with anyio.move_on_after(billing.sync_wait_seconds):
            await admission.acquire()
            admitted = True
        if not admitted:
            raise DependencyUnavailableError("Billing synchronization is busy. Retry shortly.")
        try:
            status = await run_in_threadpool(billing.process_webhook, event)
        finally:
            admission.release()
        return WebhookAck(received=True, status=status.value)

    return router
