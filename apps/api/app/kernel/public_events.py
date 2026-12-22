"""What modules offer the application's customers as events they may subscribe to (HOOK-02).

A module lists what it offers in its contribution (``Contribution.public_events``): a name a customer subscribes to, a
sentence that says what happened, the domain event it comes from, and which of that event's fields are sent. The
outgoing_webhooks module is the one reader: it sends each offered event to the endpoints of its owner, and of no one
else. Add one to a module of yours and it appears on the webhooks page (docs/features/outgoing-webhooks.md).

What is sent leaves the application for a server that a customer chose. Name identifiers and small facts, never
personal data.
"""

from __future__ import annotations

import dataclasses
import re
import typing
from collections.abc import Sequence
from dataclasses import dataclass, field
from uuid import UUID

from app.kernel.events import DomainEvent, JsonValue
from app.kernel.text import one_line

# The event a customer sends to try an endpoint. No module offers it, and every endpoint receives it when asked.
TEST_EVENT_NAME = "endpoint.test"
MAX_NAME_LENGTH = 60
MAX_DESCRIPTION_LENGTH = 200
# Lower-case words joined by dots, as the Standard Webhooks specification names event types.
_NAME = re.compile(r"[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+")


@dataclass(frozen=True, slots=True)
class EventOwner:
    """Whose an event is: one user's (their personal events) or one organization's, never both and never neither."""

    user_id: UUID | None = None
    org_id: UUID | None = None

    def __post_init__(self) -> None:
        if (self.user_id is None) == (self.org_id is None):
            raise ValueError("an event belongs to one user or one organization")


@dataclass(frozen=True, slots=True)
class OwnerFields:
    """Which fields of the domain event say whose it is. An event that names an organization is the organization's,
    whoever did what it reports; one that names none is the user's."""

    user: str = "user_id"
    org: str = "org_id"


@dataclass(frozen=True, slots=True)
class PublicEvent[E: DomainEvent]:
    """One event a customer may subscribe to.

    ``data`` names the fields of ``event`` that are sent, under those names and in the form the outbox stores them
    (a UUID or a time as text, an enum as its value). Nothing else of the event leaves the application.
    """

    name: str
    description: str
    event: type[E]
    data: tuple[str, ...]
    owner: OwnerFields = field(default_factory=OwnerFields)

    def owner_of(self, event: E) -> EventOwner | None:
        """Whose ``event`` is, or None when it names neither a user nor an organization: it is sent to no one."""
        org_id: UUID | None = getattr(event, self.owner.org)
        if org_id is not None:
            return EventOwner(org_id=org_id)
        user_id: UUID | None = getattr(event, self.owner.user)
        return None if user_id is None else EventOwner(user_id=user_id)

    def data_of(self, event: E) -> dict[str, JsonValue]:
        stored = event.payload()
        return {name: stored[name] for name in self.data}


def validate_public_events(events: Sequence[PublicEvent[typing.Any]]) -> None:
    """``ValueError`` for an offer that breaks a rule, so that it stops startup rather than reach a customer.

    The types of the fields are held by the outbox itself: ``EventHandlers.subscribe`` refuses an event with a field
    that JSON cannot hold.
    """
    names: set[str] = set()
    for offer in events:
        where = f"public event {offer.name!r}"
        if not _NAME.fullmatch(offer.name):
            raise ValueError(f"{where}: a name is lower-case words joined by dots, such as project.created")
        if len(offer.name) > MAX_NAME_LENGTH:
            raise ValueError(f"{where}: a name has at most {MAX_NAME_LENGTH} characters")
        if offer.name == TEST_EVENT_NAME:
            raise ValueError(f"{where}: this name is the test event, which no module offers")
        if offer.name in names:
            raise ValueError(f"{where} is offered twice")
        names.add(offer.name)
        if not offer.description or one_line(offer.description, MAX_DESCRIPTION_LENGTH) != offer.description:
            raise ValueError(f"{where}: the description is one line of at most {MAX_DESCRIPTION_LENGTH} characters")
        _check_fields(offer, where)


def _check_fields(offer: PublicEvent[typing.Any], where: str) -> None:
    fields = {f.name for f in dataclasses.fields(offer.event)}
    for name in (*offer.data, offer.owner.user, offer.owner.org):
        if name not in fields:
            raise ValueError(f"{where}: {offer.event.__name__} has no field {name!r}")
    hints = typing.get_type_hints(offer.event)
    for name in (offer.owner.user, offer.owner.org):
        if hints[name] not in (UUID, UUID | None):
            raise ValueError(f"{where}: {offer.event.__name__}.{name} says whose the event is, so it is a UUID")
