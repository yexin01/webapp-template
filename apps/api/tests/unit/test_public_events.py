"""The events modules offer to the application's customers (HOOK-02): what of an event is sent, whose it is, and the
rules an offer keeps. ``build_container`` checks every offer at startup."""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar
from uuid import UUID, uuid4

import pytest

from app.kernel.events import DomainEvent
from app.kernel.public_events import (
    MAX_NAME_LENGTH,
    TEST_EVENT_NAME,
    EventOwner,
    OwnerFields,
    PublicEvent,
    validate_public_events,
)

USER, ORG, THING = uuid4(), uuid4(), uuid4()


@dataclass(frozen=True, slots=True, kw_only=True)
class ThingMade(DomainEvent):
    event_type: ClassVar[str] = "things.made"
    thing_id: UUID
    user_id: UUID | None
    org_id: UUID | None
    label: str = "a"
    size: int = 0


def offered(**changes: object) -> PublicEvent[ThingMade]:
    given: dict[str, object] = {
        "name": "thing.made",
        "description": "A thing was made.",
        "event": ThingMade,
        "data": ("thing_id",),
        **changes,
    }
    return PublicEvent(**given)  # type: ignore[arg-type]


def test_an_event_that_names_an_organization_belongs_to_it_whoever_did_it() -> None:
    event = ThingMade(thing_id=THING, user_id=USER, org_id=ORG)

    assert offered().owner_of(event) == EventOwner(org_id=ORG)


def test_an_event_without_an_organization_belongs_to_its_user() -> None:
    event = ThingMade(thing_id=THING, user_id=USER, org_id=None)

    assert offered().owner_of(event) == EventOwner(user_id=USER)


def test_an_event_that_names_nobody_belongs_to_nobody() -> None:
    """Sent to no endpoint: there is no owner whose endpoints could be asked for."""
    assert offered().owner_of(ThingMade(thing_id=THING, user_id=None, org_id=None)) is None


def test_the_owner_fields_can_be_named() -> None:
    @dataclass(frozen=True, slots=True, kw_only=True)
    class Renamed(DomainEvent):
        event_type: ClassVar[str] = "things.renamed"
        owner_user_id: UUID | None
        owner_org_id: UUID | None

    public = PublicEvent("thing.renamed", "Renamed.", Renamed, (), OwnerFields("owner_user_id", "owner_org_id"))
    validate_public_events([public])

    assert public.owner_of(Renamed(owner_user_id=USER, owner_org_id=None)) == EventOwner(user_id=USER)


@pytest.mark.parametrize("owner", [{}, {"user_id": USER, "org_id": ORG}], ids=["neither", "both"])
def test_an_owner_is_exactly_one_of_the_two(owner: dict[str, UUID]) -> None:
    with pytest.raises(ValueError, match="one user or one organization"):
        EventOwner(**owner)


def test_only_the_named_fields_are_sent_in_their_json_form() -> None:
    event = ThingMade(thing_id=THING, user_id=USER, org_id=None, label="secret", size=3)

    assert offered(data=("thing_id", "size")).data_of(event) == {"thing_id": str(THING), "size": 3}
    assert offered(data=()).data_of(event) == {}


def test_a_valid_offer_passes() -> None:
    validate_public_events([offered(), offered(name="thing.made_again", data=())])


@pytest.mark.parametrize(
    ("changes", "problem"),
    [
        ({"name": "thing"}, "lower-case words joined by dots"),
        ({"name": "Thing.made"}, "lower-case words joined by dots"),
        ({"name": "thing.made."}, "lower-case words joined by dots"),
        ({"name": "thing made.now"}, "lower-case words joined by dots"),
        ({"name": "t." + "a" * MAX_NAME_LENGTH}, "at most"),
        ({"name": TEST_EVENT_NAME}, "the test event"),
        ({"description": ""}, "one line"),
        ({"description": "two\nlines"}, "one line"),
        ({"description": "zero\u200bwidth"}, "one line"),
        ({"description": "x" * 201}, "one line"),
        ({"data": ("thing_id", "nothing")}, "no field 'nothing'"),
        ({"data": ("event_type",)}, "no field 'event_type'"),
        ({"owner": OwnerFields(user="nobody")}, "no field 'nobody'"),
        ({"owner": OwnerFields(user="label")}, "UUID"),
    ],
)
def test_a_broken_offer_is_refused(changes: dict[str, object], problem: str) -> None:
    with pytest.raises(ValueError, match=problem):
        validate_public_events([offered(**changes)])


def test_two_offers_cannot_share_a_name() -> None:
    with pytest.raises(ValueError, match="offered twice"):
        validate_public_events([offered(), offered(data=())])
