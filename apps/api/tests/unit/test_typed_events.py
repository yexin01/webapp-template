"""Typed events: a stored payload is read back as its event class, and a new version keeps old payloads readable.

``Delivered.event`` reads a payload by the annotations of its event class. A payload that does not fit raises
``EventPayloadError``, whose message names the event type and the field and never a value, because the outbox logs
the error. No database is needed. ``tests/architecture/test_events.py`` runs the same round trip over the real events.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import sys
import traceback
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from enum import Enum, StrEnum
from typing import Any, ClassVar, Optional
from uuid import UUID

import pytest

from app.kernel import events
from app.kernel.application.outbox import OutboxDispatcher
from app.kernel.events import Delivered, DomainEvent, EventHandlers, EventPayloadError, StoredEvent
from app.kernel.tenancy import ContextKind
from app.modules.billing.domain import EntitlementChanged, Plan  # pack:stripe
from app.modules.identity.domain import UserDeleted
from app.modules.projects.domain import ProjectCreated
from app.modules.projects.service import ProjectService
from tests.conftest import RecordingAnalytics

USER = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
PROJECT = UUID("33333333-3333-4333-8333-333333333333")
EVENT_ID = UUID("44444444-4444-4444-8444-444444444444")
MOMENT = datetime(2026, 5, 6, 7, 8, 9, 123456, tzinfo=UTC)
# Part of a bad value that must reach no error message and no log line.
LEAK = "leak-0f3a9c"
# An amount that ``Positive`` refuses. Named, so the test's own line in a traceback shows the name, not the value.
REFUSED_AMOUNT = -73519


class Color(Enum):
    RED = "red"
    BLUE = "blue"


class Level(StrEnum):
    LOW = "low"
    HIGH = "high"


@dataclass(frozen=True, slots=True, kw_only=True)
class Everything(DomainEvent):
    """One field of every kind a payload can hold."""

    event_type: ClassVar[str] = "tests.everything"
    text: str
    count: int
    ratio: float
    flag: bool
    ident: UUID
    at: datetime
    color: Color
    level: Level
    note: str | None
    owner: UUID | None


@dataclass(frozen=True, slots=True, kw_only=True)
class WithDefaults(DomainEvent):
    event_type: ClassVar[str] = "tests.with_defaults"
    name: str
    channel: str = "email"
    retries: int = field(default_factory=lambda: 3)


@dataclass(frozen=True, slots=True, kw_only=True)
class Task(DomainEvent):
    """Version 2 renamed ``name`` to ``title``. Version 3 added ``done``, which older payloads lack."""

    event_type: ClassVar[str] = "tests.task"
    version: ClassVar[int] = 3
    title: str
    done: bool

    @classmethod
    def upgrade(cls, version: int, payload: Mapping[str, Any]) -> Mapping[str, Any]:
        return {"title": payload["name"] if version == 1 else payload["title"], "done": False}


@dataclass(frozen=True, slots=True, kw_only=True)
class Bumped(DomainEvent):
    """A version raised without an ``upgrade``: no older payload can be read."""

    event_type: ClassVar[str] = "tests.bumped"
    version: ClassVar[int] = 2
    label: str


@dataclass(frozen=True, slots=True, kw_only=True)
class Derived(DomainEvent):
    """``label`` is set by the class (``init=False``), not given: ``payload()`` writes it, and reading sets it again."""

    event_type: ClassVar[str] = "tests.derived"
    name: str
    label: str = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "label", self.name.upper())


@dataclass(frozen=True, slots=True, kw_only=True)
class Positive(DomainEvent):
    """Refuses a value that its field's type allows, as a class may in ``__post_init__``, and quotes it."""

    event_type: ClassVar[str] = "tests.positive"
    amount: int

    def __post_init__(self) -> None:
        if self.amount < 1:
            raise ValueError(f"amount must be positive, not {self.amount}")


EVERYTHING = Everything(
    text="hello",
    count=3,
    ratio=0.25,
    flag=False,
    ident=USER,
    at=MOMENT,
    color=Color.BLUE,
    level=Level.HIGH,
    note="n",
    owner=OTHER,
)
NO_OPTIONALS = dataclasses.replace(EVERYTHING, note=None, owner=None)


def through_json(event: DomainEvent) -> dict[str, Any]:
    """The payload as the database hands it back: what ``payload()`` wrote, after JSON."""
    stored_payload: dict[str, Any] = json.loads(json.dumps(event.payload()))
    return stored_payload


PAYLOAD = through_json(EVERYTHING)


def stored(event_type: str, payload: Mapping[str, Any]) -> StoredEvent:
    return StoredEvent(EVENT_ID, event_type, payload, MOMENT, 2)


def made(*fields: tuple[str, Any], **attributes: Any) -> type[DomainEvent]:
    """An event class built at run time, so its field types are objects and not annotation strings."""
    return dataclasses.make_dataclass(
        "Made",
        list(fields),
        bases=(DomainEvent,),
        namespace={"event_type": "tests.made", **attributes},
        frozen=True,
        slots=True,
        kw_only=True,
    )


def delivery(handlers: EventHandlers, event_type: str) -> Callable[[StoredEvent], None]:
    """What the outbox calls for the only handler subscribed to ``event_type``."""
    [(_, deliver)] = handlers.for_type(event_type)
    return deliver


def reads_event(delivered: Delivered[Everything]) -> None:
    _ = delivered.event


def reads_payload(delivered: Delivered[Everything]) -> None:
    _ = delivered.payload


def a_field_named_version(*, slots: bool) -> type[DomainEvent]:
    """An event class with a field of its own named ``version``: a document's version, say."""

    @dataclass(frozen=True, slots=slots, kw_only=True)
    class Document(DomainEvent):
        event_type: ClassVar[str] = "tests.document"
        version: int

    return Document


def a_version_raised_without_class_var(*, slots: bool) -> type[DomainEvent]:
    """A version raised without ``ClassVar``, which declares a field with a default instead."""

    @dataclass(frozen=True, slots=slots, kw_only=True)
    class Raised(DomainEvent):
        event_type: ClassVar[str] = "tests.raised"
        version: int = 2

    return Raised


# Each of these defines ``Renamed``, whose version 2 renamed ``name`` to ``title``, and whose ``upgrade`` leaves any
# other version to the base, which refuses it. They differ in how that ``upgrade`` reaches the base.


def calls_super_without_arguments(*, slots: bool = True) -> type[DomainEvent]:
    @dataclass(frozen=True, slots=slots, kw_only=True)
    class Renamed(DomainEvent):
        event_type: ClassVar[str] = "tests.renamed"
        version: ClassVar[int] = 3
        title: str

        @classmethod
        def upgrade(cls, version: int, payload: Mapping[str, Any]) -> Mapping[str, Any]:
            if version == 2:
                return payload
            return super().upgrade(version, payload)

    return Renamed


def keeps_super_in_a_variable() -> type[DomainEvent]:
    @dataclass(frozen=True, slots=True, kw_only=True)
    class Renamed(DomainEvent):
        event_type: ClassVar[str] = "tests.renamed"
        version: ClassVar[int] = 3
        title: str

        @classmethod
        def upgrade(cls, version: int, payload: Mapping[str, Any]) -> Mapping[str, Any]:
            base = super()
            return payload if version == 2 else base.upgrade(version, payload)

    return Renamed


def names_the_class_cell() -> type[DomainEvent]:
    """``super(__class__, cls)`` reads the cell that ``super()`` reads, and fails the same way."""

    @dataclass(frozen=True, slots=True, kw_only=True)
    class Renamed(DomainEvent):
        event_type: ClassVar[str] = "tests.renamed"
        version: ClassVar[int] = 3
        title: str

        @classmethod
        def upgrade(cls, version: int, payload: Mapping[str, Any]) -> Mapping[str, Any]:
            return payload if version == 2 else super(__class__, cls).upgrade(version, payload)

    return Renamed


def calls_super_in_a_nested_function() -> type[DomainEvent]:
    @dataclass(frozen=True, slots=True, kw_only=True)
    class Renamed(DomainEvent):
        event_type: ClassVar[str] = "tests.renamed"
        version: ClassVar[int] = 3
        title: str

        @classmethod
        def upgrade(cls, version: int, payload: Mapping[str, Any]) -> Mapping[str, Any]:
            def refuse(event: type[DomainEvent]) -> Mapping[str, Any]:
                return super().upgrade(version, payload)

            return payload if version == 2 else refuse(cls)

    return Renamed


def names_its_class_in_super() -> type[DomainEvent]:
    """The two-argument form, which the error message suggests."""

    @dataclass(frozen=True, slots=True, kw_only=True)
    class Renamed(DomainEvent):
        event_type: ClassVar[str] = "tests.renamed"
        version: ClassVar[int] = 3
        title: str

        @classmethod
        def upgrade(cls, version: int, payload: Mapping[str, Any]) -> Mapping[str, Any]:
            return payload if version == 2 else super(Renamed, cls).upgrade(version, payload)

    return Renamed


# -- Reading a payload ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("event", [EVERYTHING, NO_OPTIONALS], ids=["optional fields set", "optional fields None"])
@pytest.mark.parametrize("payload_of", [lambda e: e.payload(), through_json], ids=["as written", "through JSON"])
def test_every_kind_of_field_reads_back_as_it_was_written(
    event: Everything, payload_of: Callable[[DomainEvent], dict[str, Any]]
) -> None:
    back = Everything.from_payload(payload_of(event))
    assert back == event
    # Equality alone would let a str stand in for an enum member or a UUID.
    assert [type(getattr(back, f.name)) for f in dataclasses.fields(back)] == [
        type(getattr(event, f.name)) for f in dataclasses.fields(event)
    ]


def test_an_enum_is_read_by_its_value() -> None:
    assert Everything.from_payload({**PAYLOAD, "color": "red", "level": "low"}).color is Color.RED
    assert Everything.from_payload({**PAYLOAD, "color": "red", "level": "low"}).level is Level.LOW


@pytest.mark.parametrize(
    "moment",
    [
        MOMENT,
        datetime(2026, 5, 6, 7, 8, 9),
        datetime(2026, 5, 6, 7, 8, 9, tzinfo=timezone(timedelta(hours=5, minutes=30))),
    ],
    ids=["UTC", "naive", "offset"],
)
def test_a_datetime_keeps_its_offset(moment: datetime) -> None:
    back = Everything.from_payload(through_json(dataclasses.replace(EVERYTHING, at=moment))).at
    assert back == moment
    assert back.utcoffset() == moment.utcoffset()


def test_a_float_accepts_a_whole_number() -> None:
    """JSON has one kind of number, so a float with no fraction can come back as an int."""
    ratio = Everything.from_payload({**PAYLOAD, "ratio": 2}).ratio
    assert ratio == 2.0
    assert type(ratio) is float


@pytest.mark.parametrize(
    "value",
    [10**400, -(10**400), json.loads("1e400"), json.loads("-1e400"), float("nan")],
    ids=["an int beyond a float", "a negative one", "1e400 through JSON", "-1e400 through JSON", "NaN"],
)
def test_a_float_refuses_a_number_beyond_its_range(value: float) -> None:
    """``float()`` refuses an int beyond the range of a float (``OverflowError``), and JSON reads a number beyond it as
    an infinity. Neither is a value that ``payload()`` can have written: the database refuses an infinity and NaN."""
    with pytest.raises(EventPayloadError, match=r"^tests\.everything: field 'ratio' must be float$") as caught:
        Everything.from_payload({**PAYLOAD, "ratio": value})
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__


@pytest.mark.parametrize("hint", [Optional[UUID], UUID | None, None | UUID], ids=["Optional", "X | None", "None | X"])  # noqa: UP045
def test_every_spelling_of_an_optional_field_is_read(hint: Any) -> None:
    event = made(("owner", hint))
    handlers = EventHandlers()
    handlers.subscribe(event, "tests.reader", lambda delivered: None)
    assert event.from_payload({"owner": str(USER)}).owner == USER  # type: ignore[attr-defined]
    assert event.from_payload({"owner": None}).owner is None  # type: ignore[attr-defined]


def test_a_missing_key_without_a_default_is_refused() -> None:
    payload = {key: value for key, value in PAYLOAD.items() if key != "text"}
    with pytest.raises(EventPayloadError, match=r"^tests\.everything: field 'text' is missing$"):
        Everything.from_payload(payload)


def test_an_optional_field_without_a_default_is_not_optional_in_the_payload() -> None:
    """``X | None`` allows a null, not a missing key: adding a field needs a default (the compatibility rule)."""
    payload = {key: value for key, value in PAYLOAD.items() if key != "note"}
    with pytest.raises(EventPayloadError, match=r"field 'note' is missing"):
        Everything.from_payload(payload)


def test_a_missing_key_takes_the_default_of_its_field() -> None:
    assert WithDefaults.from_payload({"name": "a"}) == WithDefaults(name="a", channel="email", retries=3)
    assert WithDefaults.from_payload({"name": "a", "channel": "sms", "retries": 1}) == WithDefaults(
        name="a", channel="sms", retries=1
    )


def test_a_null_is_not_a_missing_key() -> None:
    with pytest.raises(EventPayloadError, match=r"field 'channel' must be str"):
        WithDefaults.from_payload({"name": "a", "channel": None})


def test_a_key_the_class_does_not_know_is_ignored() -> None:
    """A newer deployment may add a field with a default without a new version."""
    assert Everything.from_payload({**PAYLOAD, "added_later": 1, "_unknown": [LEAK]}) == EVERYTHING


WRONG_VALUES = [
    ("text", 4242),
    ("text", [LEAK]),
    ("text", None),
    ("count", LEAK),
    ("count", True),
    ("count", 2.5),
    ("count", 2.0),
    ("count", None),
    ("ratio", LEAK),
    ("ratio", "2.5"),  # a number in a string is still a string
    ("ratio", False),
    ("flag", 1),
    ("flag", LEAK),
    ("ident", LEAK),
    ("ident", 4242),
    ("ident", USER),  # a UUID is stored as a string
    ("ident", None),
    ("at", LEAK),
    ("at", 4242),
    ("at", MOMENT),  # and so is a datetime
    ("color", LEAK),
    ("color", 4242),
    ("color", None),
    ("level", LEAK),
    ("note", 4242),
    ("owner", LEAK),
    ("owner", 4242),
]


@pytest.mark.parametrize(("name", "value"), WRONG_VALUES, ids=[f"{n}={v!r}" for n, v in WRONG_VALUES])
def test_a_value_of_the_wrong_type_or_format_is_refused_without_naming_it(name: str, value: Any) -> None:
    with pytest.raises(EventPayloadError, match=rf"^tests\.everything: field '{name}' must be ") as caught:
        Everything.from_payload({**PAYLOAD, name: value})
    # Not in the message, and not in the traceback either: UUID(), fromisoformat() and Enum() quote the value.
    shown = "".join(traceback.format_exception(caught.value))
    assert str(value) not in str(caught.value)
    assert "0f3a9c" not in shown
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__


def test_values_the_class_itself_refuses_are_refused_without_naming_them() -> None:
    """The readers accept the amount, and ``__post_init__`` refuses it in a message that quotes it."""
    with pytest.raises(
        EventPayloadError, match=r"^tests\.positive: Positive refuses the values of the payload$"
    ) as caught:
        Positive.from_payload({"amount": REFUSED_AMOUNT})
    assert str(-REFUSED_AMOUNT) not in "".join(traceback.format_exception(caught.value))
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__
    assert Positive.from_payload({"amount": 3}) == Positive(amount=3)


def test_a_field_the_class_sets_itself_is_written_and_set_again_when_read() -> None:
    """An ``init=False`` field is in the payload, for a handler that reads the payload, but the class does not take it:
    reading leaves it to the class, so it is never missing and never passed."""
    derived = Derived(name="a")
    assert derived.payload() == {"name": "a", "label": "A"}
    assert Derived.from_payload(through_json(derived)) == derived
    assert Derived.from_payload({"name": "b"}) == Derived(name="b")
    assert Derived.from_payload({"name": "b", "label": LEAK}).label == "B"
    seen: list[Delivered[Derived]] = []
    handlers = EventHandlers()
    handlers.subscribe(Derived, "tests.reader", seen.append)
    delivery(handlers, "tests.derived")(stored("tests.derived", through_json(derived)))
    assert [delivered.event for delivered in seen] == [derived]


# -- Versions -------------------------------------------------------------------------------------------------------


def test_a_version_1_event_has_no_version_key() -> None:
    assert "_v" not in EVERYTHING.payload()
    assert Everything.from_payload({**PAYLOAD, "_v": 1}) == EVERYTHING


def test_an_event_above_version_1_writes_its_version() -> None:
    task = Task(title="write", done=True)
    assert task.payload() == {"_v": 3, "title": "write", "done": True}
    assert Task.from_payload(through_json(task)) == task


def test_a_payload_of_a_newer_version_is_refused() -> None:
    """A deployment that reads an event a newer one wrote fails the handler, and the outbox retries it later."""
    with pytest.raises(EventPayloadError, match=r"^tests\.everything: field '_v' is newer than version 1"):
        Everything.from_payload({**PAYLOAD, "_v": 2})
    with pytest.raises(EventPayloadError, match=r"^tests\.task: field '_v' is newer than version 3"):
        Task.from_payload({"_v": 4, "title": "write", "done": False})


@pytest.mark.parametrize("version", [0, -1, True, 1.0, "2", None], ids=repr)
def test_a_version_that_is_not_a_positive_integer_is_refused(version: Any) -> None:
    with pytest.raises(EventPayloadError, match=r"^tests\.everything: field '_v' must be an integer of 1 or more$"):
        Everything.from_payload({**PAYLOAD, "_v": version})


@pytest.mark.parametrize(
    "payload",
    [{"name": "write"}, {"_v": 1, "name": "write"}, {"_v": 2, "title": "write"}],
    ids=["no version", "version 1", "version 2"],
)
def test_an_older_payload_is_upgraded_to_the_current_shape(payload: dict[str, Any]) -> None:
    assert Task.from_payload(payload) == Task(title="write", done=False)


def test_a_payload_of_the_current_version_is_not_upgraded() -> None:
    assert Task.from_payload({"_v": 3, "title": "write", "done": True}) == Task(title="write", done=True)


def test_the_default_upgrade_refuses() -> None:
    with pytest.raises(
        EventPayloadError, match=r"^tests\.bumped: field '_v' is older than version 2, and Bumped has no"
    ):
        Bumped.from_payload({"label": "a"})
    assert Bumped.from_payload({"_v": 2, "label": "a"}) == Bumped(label="a")
    with pytest.raises(EventPayloadError, match=r"^tests\.everything: field '_v' is older than version 1"):
        Everything.upgrade(1, PAYLOAD)


@pytest.mark.parametrize("version", [0, -1, 1.5, "2", True], ids=repr)
def test_an_event_class_refuses_a_version_below_1_or_not_an_integer(version: Any) -> None:
    with pytest.raises(ValueError, match=r"^Made\.version must be an integer of 1 or more$"):
        made(("a", int), version=version)


def test_an_event_class_refuses_a_field_named_like_the_version_key() -> None:
    with pytest.raises(ValueError, match=r"^Made: no field can be named '_v'"):
        made(("_v", int))


@pytest.mark.parametrize("slots", [True, False], ids=["slotted", "not slotted"])
@pytest.mark.parametrize(
    "declare", [a_field_named_version, a_version_raised_without_class_var], ids=["a field", "ClassVar forgotten"]
)
def test_an_event_class_refuses_a_field_named_version(declare: Callable[..., type[DomainEvent]], slots: bool) -> None:
    """``version`` is the class's payload version, a ``ClassVar``. A field of that name would take its place: in a
    slotted class its slot hides the version, and in another its value would be written as the version."""
    with pytest.raises(
        ValueError, match=r"^(Document|Raised): no field can be named 'version', the payload version of the class$"
    ):
        declare(slots=slots)


def test_a_version_is_declared_as_a_class_variable_and_is_no_field() -> None:
    """The annotations are objects here, as in a module without ``from __future__ import annotations``."""
    with pytest.raises(ValueError, match=r"^Made: no field can be named 'version'"):
        made(("version", int))
    with pytest.raises(ValueError, match=r"^Made: no field can be named 'version'"):
        made(("version", int, 2))
    raised = made(("label", str), ("version", ClassVar[int], 2))
    assert raised.version == 2
    assert [f.name for f in dataclasses.fields(raised)] == ["label"]
    assert raised(label="a").payload() == {"_v": 2, "label": "a"}  # type: ignore[call-arg]


@pytest.mark.parametrize(
    "define",
    [calls_super_without_arguments, keeps_super_in_a_variable, names_the_class_cell, calls_super_in_a_nested_function],
    ids=["super().upgrade", "super() kept in a variable", "super(__class__, cls)", "super() in a nested function"],
)
def test_an_upgrade_that_calls_super_without_arguments_in_a_slotted_class_is_refused_when_defined(
    define: Callable[[], type[DomainEvent]],
) -> None:
    """``@dataclass(slots=True)`` builds the class anew, and on Python 3.12 and 3.13 its methods keep the ``__class__``
    cell of the class it replaced. ``super()`` in them then raises ``TypeError: super(type, obj): obj must be an
    instance or subtype of type`` when it runs, which for ``upgrade`` is only when an older payload is read: after a
    deploy, in production. The class statement refuses it instead, and says what works."""
    with pytest.raises(
        TypeError,
        match=(
            r"^Renamed\.upgrade calls super\(\) without arguments, which fails when it runs: @dataclass\(slots=True\) "
            r"built the class anew, and super\(\) would still look for the class it replaced\. Call "
            r"super\(Renamed, cls\)\.upgrade\(version, payload\) instead\.$"
        ),
    ):
        define()


@pytest.mark.parametrize(
    "define",
    [names_its_class_in_super, lambda: calls_super_without_arguments(slots=False)],
    ids=["super(Renamed, cls) in a slotted class", "super() in a class that is not slotted"],
)
def test_an_upgrade_that_reaches_the_base_where_super_works_is_accepted_and_the_base_refuses(
    define: Callable[[], type[DomainEvent]],
) -> None:
    renamed = define()
    assert renamed.from_payload({"_v": 2, "title": "write"}) == renamed(title="write")  # type: ignore[call-arg]
    with pytest.raises(
        EventPayloadError, match=r"^tests\.renamed: field '_v' is older than version 3, and Renamed has no upgrade$"
    ):
        renamed.from_payload({"name": "write"})


def test_the_super_check_is_on_for_the_python_versions_whose_slotted_classes_break_super() -> None:
    """The refusal applies where zero-argument ``super()`` fails in a slotted dataclass, which the API's Python, 3.12,
    is (``requires-python`` in ``pyproject.toml``). The documentation of ``dataclasses`` warns of it up to 3.13 and no
    longer from 3.14 (CPython issue gh-90562), where ``@dataclass`` points the cell at the new class."""
    assert events._SLOTS_BREAK_ZERO_ARGUMENT_SUPER is (sys.version_info < (3, 14))


def test_the_real_events_keep_the_payload_they_had_before_versions() -> None:
    org = ProjectCreated(project_id=PROJECT, user_id=USER, org_id=OTHER, context=ContextKind.ORGANIZATION)
    personal = ProjectCreated(project_id=PROJECT, user_id=USER, org_id=None, context=ContextKind.PERSONAL)
    assert org.payload() == {
        "project_id": str(PROJECT),
        "user_id": str(USER),
        "org_id": str(OTHER),
        "context": "organization",
    }
    assert personal.payload() == {
        "project_id": str(PROJECT),
        "user_id": str(USER),
        "org_id": None,
        "context": "personal",
    }
    assert UserDeleted(user_id=USER).payload() == {"user_id": str(USER)}
    entitled = EntitlementChanged(user_id=USER, plan=Plan.PRO)  # pack:stripe
    assert entitled.payload() == {"user_id": str(USER), "plan": "pro"}  # pack:stripe


@pytest.mark.parametrize(
    "event",
    [
        ProjectCreated(project_id=PROJECT, user_id=USER, org_id=None, context=ContextKind.PERSONAL),
        ProjectCreated(project_id=PROJECT, user_id=USER, org_id=OTHER, context=ContextKind.ORGANIZATION),
        UserDeleted(user_id=USER),
        EntitlementChanged(user_id=USER, plan=Plan.FREE),  # pack:stripe
    ],
    ids=[
        "personal project",
        "organization project",
        "user deleted",
        "entitlement changed",  # pack:stripe
    ],
)
def test_the_real_events_read_back(event: DomainEvent) -> None:
    assert type(event).from_payload(through_json(event)) == event


# -- Subscribing and delivering -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "hint",
    [list[str], dict[str, int], tuple[int, ...], Decimal, date, bytes, Any, object, None, str | int, str | UUID | None],
    ids=lambda hint: getattr(hint, "__name__", str(hint)),
)
def test_subscribing_an_event_with_an_unsupported_field_type_raises(hint: Any) -> None:
    handlers = EventHandlers()
    with pytest.raises(TypeError, match=r"^Made\.bad has type .*, which an event cannot hold"):
        handlers.subscribe(made(("fine", str), ("bad", hint)), "tests.reader", lambda delivered: None)
    assert handlers.for_type("tests.made") == []  # nothing was registered


def test_subscribe_keeps_refusing_a_malformed_event_type_or_name_and_a_repeated_name() -> None:
    handlers = EventHandlers()
    with pytest.raises(ValueError, match=r"event_type must look like 'module\.fact'"):
        handlers.subscribe(made(("a", int), event_type="Not Valid"), "tests.reader", lambda delivered: None)
    with pytest.raises(ValueError, match="invalid handler name"):
        handlers.subscribe(Everything, "Not Valid", lambda delivered: None)
    handlers.subscribe(Everything, "tests.reader", lambda delivered: None)
    with pytest.raises(ValueError, match=r"handler 'tests\.reader' is already subscribed to tests\.everything"):
        handlers.subscribe(Everything, "tests.reader", lambda delivered: None)
    assert [name for name, _ in handlers.for_type("tests.everything")] == ["tests.reader"]


def test_two_event_classes_cannot_share_a_type() -> None:
    """A module copied from another that kept its event type: every handler of either would get the other's events."""
    handlers = EventHandlers()
    handlers.subscribe(Everything, "tests.reader", lambda delivered: None)
    with pytest.raises(ValueError, match=r"two event classes are named tests\.everything: Everything and Made"):
        handlers.subscribe(made(("a", int), event_type="tests.everything"), "tests.other", lambda delivered: None)
    assert [name for name, _ in handlers.for_type("tests.everything")] == ["tests.reader"]
    handlers.subscribe(Everything, "tests.second", lambda delivered: None)  # the same class takes any number


def test_a_handler_gets_the_stored_event_with_its_event_parsed() -> None:
    seen: list[Delivered[Everything]] = []
    handlers = EventHandlers()
    handlers.subscribe(Everything, "tests.reader", seen.append)
    event = stored("tests.everything", PAYLOAD)
    delivery(handlers, "tests.everything")(event)
    [delivered] = seen
    assert isinstance(delivered, Delivered)
    assert isinstance(delivered, StoredEvent)
    assert delivered.event == EVERYTHING
    assert (delivered.id, delivered.event_type, delivered.payload, delivered.occurred_at, delivered.attempts) == (
        event.id,
        event.event_type,
        event.payload,
        event.occurred_at,
        event.attempts,
    )


def test_a_parse_error_from_event_propagates_out_of_the_handler() -> None:
    """The outbox runs a handler in ``try: ... except Exception`` (``OutboxDispatcher._run_handlers``): any
    exception fails that handler, and the event is retried with backoff."""
    handlers = EventHandlers()
    handlers.subscribe(Everything, "tests.reader", reads_event)
    with pytest.raises(EventPayloadError, match="field 'count' must be int"):
        delivery(handlers, "tests.everything")(stored("tests.everything", {**PAYLOAD, "count": "many"}))


def test_a_handler_that_never_reads_the_event_is_not_affected_by_its_class() -> None:
    seen: list[Any] = []

    def collects_the_payload(event: StoredEvent) -> None:
        seen.append(event.payload["anything"])

    handlers = EventHandlers()
    handlers.subscribe(Everything, "tests.collects_payload", collects_the_payload)
    delivery(handlers, "tests.everything")(stored("tests.everything", {"anything": LEAK}))  # fits no field
    assert seen == [LEAK]


def test_a_payload_that_does_not_fit_fails_its_handler_and_the_log_names_no_value(
    caplog: pytest.LogCaptureFixture,
) -> None:
    handlers = EventHandlers()
    handlers.subscribe(Everything, "tests.reads_event", reads_event)
    handlers.subscribe(Everything, "tests.reads_payload", reads_payload)
    unused: Any = None  # the transactions and the clock, which running the handlers does not touch
    dispatcher = OutboxDispatcher(unused, handlers, unused, max_attempts=1, lease_seconds=1)
    with caplog.at_level(logging.ERROR):
        failed, put_off = dispatcher._run_handlers(stored("tests.everything", {**PAYLOAD, "at": LEAK}))
    assert (failed, put_off) == (["tests.reads_event"], {})
    assert "EventPayloadError" in caplog.text  # the traceback is in the log, so the next line proves something
    assert "0f3a9c" not in caplog.text


@pytest.mark.parametrize(("context", "org_id"), [(ContextKind.PERSONAL, None), (ContextKind.ORGANIZATION, OTHER)])
def test_the_project_analytics_handler_sends_what_it_sent_before_typed_events(
    context: ContextKind, org_id: UUID | None
) -> None:
    analytics = RecordingAnalytics()
    no_transactions: Any = None  # capture_created does not open one
    handlers = EventHandlers()
    handlers.subscribe(ProjectCreated, "projects.analytics", ProjectService(no_transactions, analytics).capture_created)
    created = ProjectCreated(project_id=PROJECT, user_id=USER, org_id=org_id, context=context)
    delivery(handlers, "projects.created")(stored("projects.created", through_json(created)))
    assert analytics.events == [(str(USER), "project_created", {"context": context.value})]
    assert type(analytics.events[0][2]["context"]) is str
    assert analytics.identities == [(EVENT_ID, MOMENT)]
