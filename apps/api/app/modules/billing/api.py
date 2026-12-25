"""What other modules may use of billing: gating a feature of their own on Pro (BILL-21, ADR-0003)."""

from app.modules.billing.domain import EntitlementRequiredError
from app.modules.billing.service import BillingService

__all__ = ["BillingService", "EntitlementRequiredError"]
