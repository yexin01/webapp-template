"""Reading scans: whether it is on, and the caller's pages of today, in the personal context and in an organization
(OCR-04). No route takes a file: the files pack reads scans, and its page shows what these answer."""

# No ``from __future__ import annotations`` here: FastAPI must evaluate the
# dependency aliases defined inside the router factories at definition time.

import logging
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.kernel.diagnostics import IntegrationMode
from app.kernel.http.admission import Admission as RequestAdmission
from app.kernel.http.auth import AuthDeps, requires
from app.kernel.http.schemas import errors
from app.kernel.tenancy import TenantContext
from app.modules.ocr.domain import OCR_RUN
from app.modules.ocr.service import OcrService

logger = logging.getLogger(__name__)

# Besides 500: 401, 403 and 503 of any signed-in call (503 while tokens cannot be verified or the database is
# down). An organization route also answers 404 to a caller who is not a member (TEN-05).
OCR_ERRORS = errors(401, 403, 503)
NOT_A_MEMBER = errors(404)


class OcrStatus(BaseModel):
    """Whether scans are read, and the caller's pages of today (OCR-04)."""

    enabled: bool = Field(description="Whether scans and pictures are read: false when OCR_MODE is disabled")
    mode: IntegrationMode = Field(
        description="OCR_MODE: disabled, mock (no provider is called and no file is read; the text it gives says so), "
        "sandbox or live"
    )
    pages_used_today: int = Field(description="The caller's pages of today (UTC) that were counted")
    pages_per_day: int = Field(description="The most pages a day for one user (OCR_PAGES_PER_USER_PER_DAY)")
    pages_left_today: int = Field(
        description="What is left of the caller's day, and never more than what is left of everyone's"
    )
    max_pages_per_file: int = Field(description="The most pages of one file that are read, from its first")


class Admission(RequestAdmission):
    """The gate of the status reads (``kernel.http.admission``), of the same size and wait as request transactions
    (``module.py``).

    A status read has no request-scoped transaction and reads the day's counters on worker connections. Without a
    gate, each of a burst would wait for one on a request thread, and those past the places to wait would be refused.
    """

    def __init__(self, places: int, wait_seconds: float) -> None:
        super().__init__(
            places,
            wait_seconds,
            timeout_event="ocr_admission_timeout",
            busy_message="The server is busy. Try again shortly.",
            log=logger,
        )


def build_router(ocr: OcrService, auth: AuthDeps, mode: IntegrationMode, admission: Admission) -> APIRouter:
    # The token is verified before a request takes its place.
    router = APIRouter(
        tags=["ocr"], dependencies=[Depends(auth.authenticate), Depends(admission.place, scope="function")]
    )
    Personal = Annotated[TenantContext, Depends(auth.personal)]
    Organization = Annotated[TenantContext, Depends(auth.organization)]

    def status(ctx: TenantContext) -> OcrStatus:
        usage = ocr.usage(ctx)
        return OcrStatus(
            enabled=ocr.available,
            mode=mode,
            pages_used_today=usage.pages_used_today,
            pages_per_day=usage.pages_per_day,
            pages_left_today=usage.pages_left_today,
            max_pages_per_file=ocr.max_pages_per_file,
        )

    @router.get(
        "/ocr",
        summary="Get Ocr Status",
        response_model=OcrStatus,
        responses=OCR_ERRORS,
        dependencies=[requires(OCR_RUN)],
    )
    def get_ocr_status(ctx: Personal) -> OcrStatus:
        """Whether scans and pictures are read, and how many pages of today are left."""
        return status(ctx)

    @router.get(
        "/orgs/{org_id}/ocr",
        summary="Get Org Ocr Status",
        response_model=OcrStatus,
        responses={**OCR_ERRORS, **NOT_A_MEMBER},
        dependencies=[requires(OCR_RUN)],
    )
    def get_org_ocr_status(ctx: Organization) -> OcrStatus:
        """The same, for a member of the organization: the pages are the member's own."""
        return status(ctx)

    return router
