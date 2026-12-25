"""Every domain event a module defines can be stored and read back (api-arch-typed-events).

``EventHandlers.subscribe`` checks the event class it is given, but a module can define an event that no
handler subscribes to yet. This test imports every module and checks every ``DomainEvent`` subclass in
``app.modules``, so an event is safe to subscribe to later: its field types are ones a payload can hold, and a
sample of it survives ``payload()``, JSON and ``from_payload()``.

The sample gives each field a fixed value of its type (an optional field both ``None`` and a value). An event
whose constructor refuses such values needs a test of its own.
"""

from __future__ import annotations

import dataclasses
import importlib
import json
import pkgutil
import sys
import types
import typing
from collections import Counter
from datetime import UTC, datetime
from enum import Enum
from uuid import UUID

import pytest

import app.modules
from app.kernel.events import DomainEvent, EventHandlers

KNOWN_EVENT_TYPES = {
    "projects.created",
    "identity.user_deleted",
    "billing.entitlement_changed",  # pack:stripe
}
IDENTIFIER = UUID("00000000-0000-4000-8000-000000000001")
MOMENT = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)


def _event_classes() -> list[type[DomainEvent]]:
    for info in pkgutil.walk_packages(app.modules.__path__, "app.modules."):
        importlib.import_module(info.name)
    found: list[type[DomainEvent]] = []
    pending = [DomainEvent]
    while pending:
        for event in pending.pop().__subclasses__():
            pending.append(event)
            # A slotted dataclass is built twice, and the first class stays among the subclasses: keep the one
            # its module holds. Classes outside the modules (the tests define their own events) are not checked.
            module = sys.modules.get(event.__module__)
            if event.__module__.startswith("app.modules.") and getattr(module, event.__qualname__, None) is event:
                found.append(event)
    return sorted(found, key=lambda event: (event.__module__, event.__qualname__))


EVENTS = _event_classes()


def _name(event: type[DomainEvent]) -> str:
    return f"{event.__module__.removeprefix('app.modules.')}.{event.__qualname__}"


def _sample(hint: object, *, present: bool) -> object:
    """A value for a field of type ``hint``; an optional field is ``None`` unless ``present``."""
    if typing.get_origin(hint) in (typing.Union, types.UnionType):
        members = [member for member in typing.get_args(hint) if member is not type(None)]
        return _sample(members[0], present=present) if present else None
    if hint is str:
        return "x"
    if hint is bool:
        return True
    if hint is int:
        return 2  # not 1, the version every class starts at: a value mistaken for the version would show
    if hint is float:
        return 1.5
    if hint is UUID:
        return IDENTIFIER
    if hint is datetime:
        return MOMENT
    if isinstance(hint, type) and issubclass(hint, Enum):
        return next(iter(hint))
    raise AssertionError(f"no sample for the field type {hint}")


def _sample_event(event: type[DomainEvent], *, present: bool) -> DomainEvent:
    """A sample of every field the class takes. A field it sets itself (``init=False``) is set by the class."""
    hints = typing.get_type_hints(event)
    return event(**{f.name: _sample(hints[f.name], present=present) for f in dataclasses.fields(event) if f.init})


optional_fields = pytest.mark.parametrize("present", [True, False], ids=["optional fields set", "optional fields None"])


def test_the_events_of_the_modules_are_found() -> None:
    assert {event.event_type for event in EVENTS} >= KNOWN_EVENT_TYPES


def test_no_two_events_of_the_modules_share_a_type() -> None:
    """The outbox tells events apart by their type alone. A subscription refuses a second class for a type; this holds
    the same for an event that nothing subscribes to."""
    declared = Counter(event.event_type for event in EVENTS)
    assert [event_type for event_type, classes in declared.items() if classes > 1] == []


@pytest.mark.parametrize("event", EVENTS, ids=_name)
def test_an_event_can_be_subscribed_to(event: type[DomainEvent]) -> None:
    """Its event type is well formed and every field has a type a payload can hold."""
    EventHandlers().subscribe(event, "architecture.check", lambda delivered: None)


@pytest.mark.parametrize("event", EVENTS, ids=_name)
@optional_fields
def test_a_payload_reads_back_as_the_event_it_came_from(event: type[DomainEvent], present: bool) -> None:
    sample = _sample_event(event, present=present)
    assert event.from_payload(sample.payload()) == sample


@pytest.mark.parametrize("event", EVENTS, ids=_name)
@optional_fields
def test_a_payload_survives_json(event: type[DomainEvent], present: bool) -> None:
    """The database keeps the payload as JSON, so what is read back has been through it."""
    sample = _sample_event(event, present=present)
    assert event.from_payload(json.loads(json.dumps(sample.payload()))) == sample
