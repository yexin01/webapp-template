"""The base of every input a caller sends: a request body, a tool's arguments.

It lives outside the HTTP layer, so that a use case may name the inputs it takes; ``app.kernel.http.schemas`` hands
it on to routes."""

from __future__ import annotations

from typing import Any, ClassVar

from pydantic import BaseModel, ConfigDict, model_validator

# The most errors a validation problem (422) lists, so a body that fails in many ways never
# produces a response many times its size.
MAX_VALIDATION_ERRORS = 20
# The most list items and object members one input holds, all together. Every value that fails validation is an
# error of its own, and all are built before any is listed, on the event loop: a body of 1 MB holds half a million
# of them, which took seconds of CPU and hundreds of megabytes (SEC-09). A model that takes long lists raises
# ``max_items``, and bounds those lists' items too.
MAX_INPUT_ITEMS = 1_000


class StrictInput(BaseModel):
    """No unknown fields, no NUL, no ``NaN`` or infinite number, and at most ``max_items`` items. Surrounding
    whitespace goes from every string."""

    # A JSON reader takes NaN and Infinity, which are not JSON: no column or response holds them.
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)
    max_items: ClassVar[int] = MAX_INPUT_ITEMS

    @model_validator(mode="before")
    @classmethod
    def _bounded_and_without_nul(cls, data: Any) -> Any:
        _refuse_nul_and_more_items_than(cls.max_items, data)
        return data

    @model_validator(mode="before")
    @classmethod
    def _few_unknown_keys(cls, data: Any) -> Any:
        # Each unknown key would be an error of its own, costing many times the body's size to build:
        # past what a response lists, the body is one error. A model that takes any name has no unknown key.
        if cls.model_config.get("extra") == "allow":
            return data
        if isinstance(data, dict) and len(data) > len(cls.model_fields) + MAX_VALIDATION_ERRORS:
            raise ValueError("Too many unknown fields.")
        return data


def _refuse_nul_and_more_items_than(max_items: int, value: Any) -> None:
    # Iterative, so deeply nested input cannot exhaust the stack (a 500 instead of a 422). The items are counted
    # before they are walked, so an input past the bound costs no more than one at it.
    pending = [value]
    items = 0
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            # PostgreSQL text cannot hold U+0000; refuse it here as invalid input (422), not as a 500 at write time.
            if "\x00" in item:
                raise ValueError("Text must not contain NUL characters.")
        elif isinstance(item, dict | list | tuple):
            items += len(item)
            if items > max_items:
                raise ValueError(f"An input holds at most {max_items} list items and object members in all.")
            if isinstance(item, dict):
                pending.extend(item.keys())
                pending.extend(item.values())
            else:
                pending.extend(item)
