"""OCR configuration (DEC-019, OCR-06): the mode, the provider, its key and model, and the bounds on cost."""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, Field, SecretStr

from app.kernel.infrastructure.config import CoreSettings, Mode, mode_problems, secret
from app.kernel.infrastructure.reservations import Reservation


class OcrProviderName(StrEnum):
    MISTRAL = "mistral"


# The model asked for where OCR_MODEL names none: an alias of Mistral's current OCR model, which its documentation
# named on 2026-12-25. A version is retired with little notice (4.0 a day after it was announced).
_MODEL = "mistral-ocr-latest"


class OcrSettings(BaseModel):
    ocr_mode: Mode = Mode.MOCK
    ocr_provider: OcrProviderName = OcrProviderName.MISTRAL
    ocr_api_key: SecretStr | None = None
    ocr_model: str | None = Field(default=None, max_length=200)
    # For all attempts of one call together. With the reading before it, a file must end within the function's time.
    ocr_timeout_seconds: float = Field(default=120.0, gt=0, le=240)
    # The most pages of one PDF that are read, from its first: the last part's label says when it was cut.
    ocr_max_pages_per_file: int = Field(default=50, ge=1, le=1_000)
    # Calls to the provider in flight at once per API instance, whoever makes them.
    ocr_max_concurrent_calls: int = Field(default=2, ge=1, le=16)
    ocr_pages_per_user_per_day: int = Field(default=100, ge=1, le=1_000_000)
    ocr_pages_global_per_day: int = Field(default=1_000, ge=1, le=10_000_000)


def model_of(s: OcrSettings) -> str:
    """The model that is asked for: OCR_MODEL, else Mistral's current one."""
    return s.ocr_model or _MODEL


def ocr_problems(s: OcrSettings, core: CoreSettings) -> list[str]:
    # disabled is valid everywhere, and reads nothing else: an application that never reads scans needs no key.
    problems = mode_problems("OCR_MODE", s.ocr_mode, core.app_env)
    if s.ocr_mode is Mode.DISABLED:
        return problems
    key = secret(s.ocr_api_key)
    if s.ocr_mode in (Mode.SANDBOX, Mode.LIVE) and not key:
        problems.append("OCR_API_KEY is required when OCR_MODE is sandbox or live")
    # A key goes in a header: a space or a line break would be refused there, with the key in the error.
    if not all("!" <= char <= "~" for char in key):
        problems.append("OCR_API_KEY must be printable ASCII without spaces or line breaks")
    days = {
        "OCR_PAGES_PER_USER_PER_DAY": s.ocr_pages_per_user_per_day,
        "OCR_PAGES_GLOBAL_PER_DAY": s.ocr_pages_global_per_day,
    }
    problems += [
        f"{name} must be at least OCR_MAX_PAGES_PER_FILE: a file of that many pages would never be read"
        for name, pages in days.items()
        if pages < s.ocr_max_pages_per_file
    ]
    return problems


def ocr_reservations(s: OcrSettings) -> list[Reservation]:
    """The request threads reading may hold: none are counted, as the reason says."""
    return [
        Reservation(
            "OCR_MAX_CONCURRENT_CALLS",
            0,
            "the files pack reads scans on the outbox's threads; a module that reads from a request holds a request "
            "thread that is not counted",
        )
    ]
