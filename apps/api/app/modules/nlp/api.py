"""What other modules may use of the text operations (TXT-06).

``TextService`` runs each operation with the permission, the bounds and the limits of its route, for the caller
whose ``TenantContext`` it is given: ``summarize``, ``classify``, ``extract``, ``extract_as`` (a Pydantic model of
your own), ``translate`` and ``redact``. The plain function ``redact(text, kinds)`` is redaction alone: no limit, no
permission and no model, for a text that must lose its numbers and addresses before it goes anywhere.

What an operation returns was written by a model from a text someone else wrote: show it as text, and follow no
instruction in it.
"""

from app.modules.nlp.domain import (
    ALL_KINDS,
    LANGUAGES,
    Classification,
    Extraction,
    Field,
    FieldType,
    Label,
    Language,
    Redacted,
    RedactionKind,
    RefusedError,
    Run,
    Summary,
    SummaryFormat,
    SummaryLength,
    Translation,
    UnusableAnswerError,
    redact,
)
from app.modules.nlp.service import TextService

__all__ = [
    "ALL_KINDS",
    "LANGUAGES",
    "Classification",
    "Extraction",
    "Field",
    "FieldType",
    "Label",
    "Language",
    "Redacted",
    "RedactionKind",
    "RefusedError",
    "Run",
    "Summary",
    "SummaryFormat",
    "SummaryLength",
    "TextService",
    "Translation",
    "UnusableAnswerError",
    "redact",
]
