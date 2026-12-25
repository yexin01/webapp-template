"""Search over the application's rows: its one setting (FIND-03). No provider, no mode and no key."""

from __future__ import annotations

from pydantic import BaseModel, Field


class AppSearchSettings(BaseModel):
    # One count for a search, however many sources it asks. The dialog searches once for each pause in typing, so
    # the limit is far above what the provider-backed searches allow.
    app_search_searches_per_user_per_minute: int = Field(default=120, ge=1, le=600)
