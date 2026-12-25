"""The text operations' configuration (TXT-02): how long a request may take, how many run at once, and how many a
user starts in a minute. No mode and no key of its own: the model is the ``llm`` pack's, with its limits and its
budgets."""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.kernel.infrastructure.reservations import Reservation


class NlpSettings(BaseModel):
    # One request, all of its model calls together. The default ends before the 90 seconds the browser of this
    # template waits for a call that reaches a provider, so that it is the server that says what went wrong, and
    # nothing is paid for that nobody waits for. An app that raises it raises the browser's wait too.
    nlp_run_seconds: float = Field(default=80.0, ge=10, le=600)
    # Operations in flight at once per API instance, on threads of their own.
    nlp_max_concurrent_runs: int = Field(default=4, ge=1, le=16)
    # Operations one user starts in a minute, whatever they do. One operation on a long text is several model calls,
    # which count against the user's LLM_CALLS_PER_USER_PER_MINUTE as well.
    nlp_calls_per_user_per_minute: int = Field(default=20, ge=1, le=600)


def nlp_reservations(s: NlpSettings) -> list[Reservation]:
    """The request threads the text operations may hold: none are counted, as the reason says."""
    return [
        Reservation(
            "NLP_MAX_CONCURRENT_RUNS",
            0,
            "the routes run on threads of their own (OwnThreads); a module that calls TextService from a request "
            "holds a request thread that is not counted",
        )
    ]
