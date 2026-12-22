"""The assistant's configuration: what bounds a run (AST-02), and what the app adds to the instructions."""

from __future__ import annotations

from pydantic import BaseModel, Field

from app.kernel.infrastructure.reservations import Reservation


class AssistantSettings(BaseModel):
    # Added to what the model is told, after the rules: who the app serves, what it should help with.
    assistant_instructions: str | None = Field(default=None, max_length=4_000)
    # Calls of the model in one run. The last offers no tools, so that a run ends in an answer.
    assistant_max_steps: int = Field(default=8, ge=1, le=16)
    assistant_run_seconds: int = Field(default=120, ge=10, le=600)
    assistant_runs_per_user_per_minute: int = Field(default=10, ge=1, le=600)
    # Runs at once per API instance, each on a thread of its own, outside the request threads.
    assistant_max_concurrent_runs: int = Field(default=4, ge=1, le=16)


def assistant_reservations(s: AssistantSettings) -> list[Reservation]:
    """A run holds a thread of its own until it ends, not a request thread."""
    return [Reservation("ASSISTANT_MAX_CONCURRENT_RUNS", 0, "assistant runs, each on a thread of its own")]
