"""The base of every input a caller sends: a request body, a tool's arguments.

It lives outside the HTTP layer, so that a use case may name the tools it runs (``app.kernel.model_tools``);
``app.kernel.http.schemas`` hands it on to routes."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, model_validator

# The most errors a validation problem (422) lists, so a body that fails in many ways never
# produces a response many times its size.
MAX_VALIDATION_ERRORS = 20


class StrictInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    @model_validator(mode="before")
    @classmethod
    def _no_nul_characters(cls, data: Any) -> Any:
        # PostgreSQL text cannot hold U+0000; refuse it here as invalid input (422), not as a 500 at write time.
        if _contains_nul(data):
            raise ValueError("Text must not contain NUL characters.")
        return data

    @model_validator(mode="before")
    @classmethod
    def _few_unknown_keys(cls, data: Any) -> Any:
        # Each unknown key would be an error of its own, costing many times the body's size to build:
        # past what a response lists, the body is one error.
        if isinstance(data, dict) and len(data) > len(cls.model_fields) + MAX_VALIDATION_ERRORS:
            raise ValueError("Too many unknown fields.")
        return data


def _contains_nul(value: Any) -> bool:
    # Iterative, so deeply nested input cannot exhaust the stack (a 500 instead of a 422).
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            if "\x00" in item:
                return True
        elif isinstance(item, dict):
            pending.extend(item.keys())
            pending.extend(item.values())
        elif isinstance(item, list | tuple):
            pending.extend(item)
    return False
