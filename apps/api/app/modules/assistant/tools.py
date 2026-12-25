"""The assistant's own tool: the time, which a model does not know."""

from __future__ import annotations

from datetime import UTC, datetime

from pydantic import BaseModel

from app.kernel.http.schemas import StrictInput
from app.kernel.model_tools import ModelTool
from app.kernel.ports import Clock
from app.kernel.tenancy import TenantContext
from app.modules.assistant.domain import ASSISTANT_USE


class CurrentTime(StrictInput):
    pass


class TimeNow(BaseModel):
    utc: datetime
    weekday: str


def build_model_tools(clock: Clock) -> list[ModelTool]:
    def current_time(_ctx: TenantContext, _args: CurrentTime) -> TimeNow:
        now = clock.now().astimezone(UTC)
        return TimeNow(utc=now, weekday=f"{now:%A}")

    return [
        ModelTool(
            name="current_time",
            label="Check the time",
            description="The current date and time in UTC, and the day of the week.",
            input=CurrentTime,
            requirement=ASSISTANT_USE,
            run=current_time,
            untrusted=False,  # nobody else wrote a word of it
        )
    ]
