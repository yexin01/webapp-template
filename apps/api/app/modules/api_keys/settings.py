"""API keys: configuration (KEY-08, KEY-11)."""

from __future__ import annotations

from pydantic import BaseModel, Field


class ApiKeySettings(BaseModel):
    # False refuses every key at once, and no new one is made: keys that exist are listed and can be revoked.
    api_keys_enabled: bool = True
    api_key_requests_per_minute: int = Field(default=120, ge=1, le=100_000)
