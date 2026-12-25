"""Domain events and the transactional outbox contract.

A module records an event inside the transaction that changes state. The event
is written to the outbox table in that same transaction, so it exists if and
only if the change committed. Handlers run after commit, either right after
the response or from the ``drain-outbox`` job, and they run **at least once**:
every handler must be idempotent.

Payloads hold identifiers and small facts only. They never hold personal data
beyond internal IDs, and never hold secrets.

A handler can take a ``Delivered[E]``: the stored event, whose ``event``
property reads the payload back as the event class ``E``, so the handler uses
typed fields instead of parsing the payload by hand. A field is a ``str``,
``int``, ``float``, ``bool``, ``UUID``, ``datetime``, an ``Enum`` (stored by its
value), or one of these or ``None``; ``subscribe`` refuses any other type. A
handler that takes a ``StoredEvent`` and reads ``payload`` itself still works.

A stored event can be read by a deployment other than the one that wrote it (a
retry after a rolling deploy), so a payload carries the ``version`` of its event
class once that is above 1. Adding a field with a default needs no new version:
a reader ignores keys it does not know and takes the default for a missing one.
Renaming, removing or retyping a field does: raise ``version`` and override
``upgrade``, which turns the payload of any older version into the current
shape. A reader refuses a version newer than its own, and the outbox retries
that event later.

A handler subscribed with ``slow=True`` waits for a system that is not ours or
a user's (a provider, a customer's server), or works for seconds. The type of
its event is **slow** as a whole, because an event is claimed as a whole, and
the outbox gives slow events places of their own (``SLOW_PLACES``), so that
they never hold back the events of another module. A slow handler holds no
database connection while it waits: it reads what it needs, closes its
transaction, waits, and records the outcome in another. One wait does not make a
handler slow: one the handler itself bounds to two seconds, as the analytics
send is. Marking it would make its whole event type slow, the handlers other
modules subscribed to it included.

A handler that cannot do its part without being wrong raises one of two errors.
``RetryLaterError``: it tried, and another system did not do its part; a failed
attempt, retried with backoff. ``PutOffError``: it did not try, because it is not
yet the event's time; no attempt is counted, and the event is due again when the
handler says.
"""

from __future__ import annotations

import dataclasses
import dis
import inspect
import itertools
import math
import re
import types
import typing
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum
from typing import Any, ClassVar, Self
from uuid import UUID

_EVENT_TYPE = re.compile(r"^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$")
_HANDLER_NAME = re.compile(r"^[a-z][a-z0-9_.-]{1,80}$")
# The payload key of a version above 1. A field cannot have this name.
_VERSION_KEY = "_v"
# An annotation's text that declares a ClassVar: ClassVar, ClassVar[...] or <module>.ClassVar[...].
_CLASS_VARIABLE = re.compile(r"\s*(?:\w+\s*\.\s*)?ClassVar\b")
# How many runs of passes after a response handle slow events at once, per API process, one request's pass having all
# but one of them at most (``AfterResponseDispatch``). They have places of their own, so that a system that answers
# slowly, or never, holds only these.
SLOW_PLACES = 4
# An event older than this is no longer put off (``PutOffError``): the round is a failed attempt, so no event lives for
# ever.
PUT_OFF_LIMIT = timedelta(days=7)
# The moment a put-off event is due again is kept within these, from now: a moment that has passed cannot turn a drain
# in a loop, and a year named by mistake is asked again tomorrow.
PUT_OFF_SHORTEST = timedelta(seconds=1)
PUT_OFF_LONGEST = timedelta(days=1)

JsonValue = str | int | float | bool | None


class RetryLaterError(Exception):
    """A handler raises it when another system, which it does not control, did not do its part: the event is a failed
    attempt, retried like any other, and reported as a warning without a traceback (``outbox_handler_retry``) rather
    than as an error of this application. Its message is never logged."""


class PutOffError(Exception):
    """A handler raises it when it is not yet the event's time (an endpoint is left alone, every place is taken):
    nothing was tried, so no attempt is counted, and the event is due again at ``until``, kept between
    ``PUT_OFF_SHORTEST`` and ``PUT_OFF_LONGEST`` from now. An event older than ``PUT_OFF_LIMIT`` is not put off any
    longer: the round is a failed attempt, as with ``RetryLaterError``. Its reason is never logged or stored.

    All the event's handlers run again then, those that succeeded too, as after a failure, and this can go on for
    ``PUT_OFF_LIMIT``. So an event that may be put off has one handler, or handlers that may run many times over
    days: an idempotency key that a provider keeps for 24 hours does not cover it."""

    def __init__(self, reason: str, *, until: datetime) -> None:
        # Refused here, in the handler: compared with the clock's time it would fail once every handler had run.
        if until.utcoffset() is None:
            raise ValueError("until needs a time zone")
        super().__init__(reason)
        self.until = until


class EventPayloadError(ValueError):
    """A stored payload cannot be read as its event class.

    The message names the event type and the field, never a value: it reaches the logs.
    """


def _slots_break_zero_argument_super() -> bool:
    """Whether ``super()`` without arguments fails in a method of a ``@dataclass(slots=True)`` class on this Python.

    Such a class is built anew, and Python 3.12 and 3.13 leave its methods the ``__class__`` cell of the class it
    replaced, so ``super()`` raises ``TypeError: super(type, obj): obj must be an instance or subtype of type`` (CPython
    issue gh-90562; the documentation of ``dataclasses`` warns of it up to 3.13). Tried, not looked up by version.
    """

    @dataclass(slots=True)
    class Rebuilt:
        def parent(self) -> object:
            return super()

    try:
        Rebuilt().parent()
    except TypeError:
        return True
    return False


_SLOTS_BREAK_ZERO_ARGUMENT_SUPER = _slots_break_zero_argument_super()


@dataclass(frozen=True, slots=True, kw_only=True)
class DomainEvent:
    """Base class for events. Subclasses set ``event_type`` as ``<module>.<fact>``.

    ``version`` is the shape of the payload. A subclass that renames, removes or retypes a field raises it, as
    ``version: ClassVar[int] = 2``, and overrides ``upgrade``. Adding a field with a default needs neither. No field
    can be named ``version`` or ``_v``.
    """

    event_type: ClassVar[str]
    version: ClassVar[int] = 1

    def __init_subclass__(cls) -> None:
        # No super() call: slots=True rebuilds the class, which breaks zero-argument super(), and object does nothing.
        # This runs before @dataclass reads the class body, so a field is known by its annotation only.
        declared = inspect.get_annotations(cls)
        if _VERSION_KEY in declared:
            raise ValueError(f"{cls.__name__}: no field can be named {_VERSION_KEY!r}, the payload key of the version")
        if "version" in declared and not _is_class_variable(declared["version"]):
            raise ValueError(f"{cls.__name__}: no field can be named 'version', the payload version of the class")
        if type(cls.version) is not int or cls.version < 1:
            raise ValueError(f"{cls.__name__}.version must be an integer of 1 or more")
        if _SLOTS_BREAK_ZERO_ARGUMENT_SUPER:
            _refuse_zero_argument_super(cls)

    def payload(self) -> dict[str, JsonValue]:
        fields = {f.name: _json(getattr(self, f.name)) for f in dataclasses.fields(self)}
        return {_VERSION_KEY: self.version, **fields} if self.version > 1 else fields

    @classmethod
    def upgrade(cls, version: int, payload: Mapping[str, Any]) -> Mapping[str, Any]:
        """Turn the payload of an older ``version`` into the shape of this class's ``version``.

        A class that raises its ``version`` overrides this to handle every older one, from 1 on. Raise
        ``EventPayloadError`` for a payload it cannot upgrade. The default has nothing to upgrade from: no
        older version exists until a class raises its own. An override that leaves a version to this one calls
        ``super(Name, cls).upgrade(version, payload)``: the class statement refuses ``super()`` without arguments
        here, which fails in a slotted class when it runs.
        """
        raise _refuse(cls, _VERSION_KEY, f"is older than version {cls.version}, and {cls.__name__} has no upgrade")

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> Self:
        """The event that ``payload`` stores. Raises ``EventPayloadError`` if the payload does not fit the class.

        A key the class does not know is ignored, and a missing key takes the field's default. A field the class sets
        itself (``init=False``) is not read: the class sets it again. A payload of an older version goes through
        ``upgrade`` first. One of a newer version is refused: a newer deployment wrote it, and the outbox retries it
        later. So are values the class refuses when it is built (in ``__post_init__``).
        """
        version = payload.get(_VERSION_KEY, 1)
        if type(version) is not int or version < 1:
            raise _refuse(cls, _VERSION_KEY, "must be an integer of 1 or more")
        if version > cls.version:
            raise _refuse(cls, _VERSION_KEY, f"is newer than version {cls.version}, the newest this code reads")
        if version < cls.version:
            payload = cls.upgrade(version, payload)
        values: dict[str, Any] = {}
        for field, hint, read in _readers(cls):
            if not field.init:
                continue
            if field.name in payload:
                try:
                    values[field.name] = read(payload[field.name])
                except ValueError:
                    # From None: UUID(), fromisoformat() and Enum() quote the value in their error, which is logged.
                    raise _refuse(cls, field.name, f"must be {_name(hint)}") from None
            elif field.default is dataclasses.MISSING and field.default_factory is dataclasses.MISSING:
                raise _refuse(cls, field.name, "is missing")
        try:
            return cls(**values)
        except ValueError:
            # From None, for the same reason: a class that refuses a value tends to quote it.
            raise EventPayloadError(f"{cls.event_type}: {cls.__name__} refuses the values of the payload") from None


def _refuse(event: type[DomainEvent], field: str, problem: str) -> EventPayloadError:
    return EventPayloadError(f"{event.event_type}: field {field!r} {problem}")


def _is_class_variable(annotation: object) -> bool:
    """Whether an annotation in a class body declares a ``ClassVar`` rather than a field.

    Under ``from __future__ import annotations`` the annotation is its text, such as ``ClassVar[int]`` or
    ``typing.ClassVar[int]``, and ``dataclass`` too decides by the name.
    """
    if isinstance(annotation, str):
        return _CLASS_VARIABLE.match(annotation) is not None
    return annotation is ClassVar or typing.get_origin(annotation) is ClassVar


def _refuse_zero_argument_super(event: type[DomainEvent]) -> None:
    """``TypeError`` for an ``upgrade`` of ``event`` whose ``super()`` without arguments would fail when it runs.

    ``@dataclass(slots=True)`` builds a new class, and ``__init_subclass__`` runs for it too. Its methods keep the
    ``__class__`` cell of the class it replaced, which ``super()`` looks in and the new class does not derive from.
    Nothing would fail before an older payload is read, so the class statement fails instead.
    """
    upgrade = vars(event).get("upgrade")
    function = getattr(upgrade, "__func__", upgrade)  # a classmethod's function
    if not isinstance(function, types.FunctionType) or "__class__" not in function.__code__.co_freevars:
        return
    code, cells = function.__code__, function.__closure__ or ()
    defining = cells[code.co_freevars.index("__class__")].cell_contents
    if isinstance(defining, type) and issubclass(event, defining):
        return  # not built anew: super() works
    if _calls_super_without_arguments(code):
        raise TypeError(
            f"{event.__name__}.upgrade calls super() without arguments, which fails when it runs: "
            "@dataclass(slots=True) built the class anew, and super() would still look for the class it replaced. "
            f"Call super({event.__name__}, cls).upgrade(version, payload) instead."
        )


def _calls_super_without_arguments(code: types.CodeType) -> bool:
    """Whether ``code``, or a function nested in it, calls ``super()`` without arguments.

    The compiler loads ``super`` and then either calls it with nothing or loads the ``__class__`` cell
    (``super().upgrade``; ``super(__class__, cls)`` reads that cell too). The two-argument form loads its class.
    """
    instructions = [i for i in dis.get_instructions(code) if i.opname != "EXTENDED_ARG"]
    for loaded, then in itertools.pairwise(instructions):
        if (loaded.opname, loaded.argval) == ("LOAD_GLOBAL", "super") and (
            (then.opname, then.arg) == ("CALL", 0) or (then.opname, then.argval) == ("LOAD_DEREF", "__class__")
        ):
            return True
    return any(isinstance(const, types.CodeType) and _calls_super_without_arguments(const) for const in code.co_consts)


def _json(value: object) -> JsonValue:
    if value is None or isinstance(value, str | int | float | bool):
        return value
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Enum):
        return _json(value.value)
    raise TypeError(f"event payload values must be scalars, UUIDs, datetimes, or enums: {type(value).__name__}")


# How a stored value becomes a field. A reader raises ValueError for a value of the wrong type or format.
_Reader = Callable[[object], Any]


def _read_str(value: object) -> str:
    if isinstance(value, str):
        return value
    raise ValueError


def _read_bool(value: object) -> bool:
    if isinstance(value, bool):
        return value
    raise ValueError


def _read_int(value: object) -> int:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    raise ValueError


def _read_float(value: object) -> float:
    # JSON has one kind of number: a float with no fraction can come back from the database as an int. A number beyond
    # the range of a float is refused: JSON reads it as an infinity, and float() refuses such an int. So is NaN.
    if isinstance(value, int | float) and not isinstance(value, bool):
        try:
            number = float(value)
        except OverflowError:
            raise ValueError from None
        if math.isfinite(number):
            return number
    raise ValueError


def _read_uuid(value: object) -> UUID:
    return UUID(_read_str(value))


def _read_datetime(value: object) -> datetime:
    return datetime.fromisoformat(_read_str(value))


_SCALARS: dict[object, _Reader] = {
    str: _read_str,
    bool: _read_bool,
    int: _read_int,
    float: _read_float,
    UUID: _read_uuid,
    datetime: _read_datetime,
}


def _name(hint: object) -> str:
    return hint.__name__ if isinstance(hint, type) else str(hint)


def _reader(hint: object, where: str) -> _Reader:
    """The function that reads a stored value as ``hint``. ``TypeError`` for a type an event field cannot have."""
    if hint in _SCALARS:
        return _SCALARS[hint]
    if isinstance(hint, type) and issubclass(hint, Enum):
        return hint  # Enum(value) finds the member by its value
    members = typing.get_args(hint)
    if typing.get_origin(hint) in (typing.Union, types.UnionType) and len(members) == 2 and type(None) in members:
        read = _reader(next(m for m in members if m is not type(None)), where)
        return lambda value: None if value is None else read(value)
    raise TypeError(
        f"{where} has type {_name(hint)}, which an event cannot hold: "
        "use str, int, float, bool, UUID, datetime, an Enum, or one of these or None"
    )


def _readers(event: type[DomainEvent]) -> list[tuple[dataclasses.Field[Any], object, _Reader]]:
    """Each field of ``event`` with its type and its reader. ``TypeError`` names the first field no reader fits."""
    hints = typing.get_type_hints(event)
    return [
        (field, hints[field.name], _reader(hints[field.name], f"{event.__name__}.{field.name}"))
        for field in dataclasses.fields(event)
    ]


@dataclass(frozen=True, slots=True)
class StoredEvent:
    """An event as read back from the outbox."""

    id: UUID
    event_type: str
    payload: Mapping[str, Any]
    occurred_at: datetime
    attempts: int


@dataclass(frozen=True, slots=True)
class Delivered[E: DomainEvent](StoredEvent):
    """A stored event handed to a handler that subscribed to the event class ``E``.

    ``event`` reads the payload as ``E`` each time it is used, and raises ``EventPayloadError`` if the payload does
    not fit. Nothing is read until a handler uses it, so a handler that only reads ``payload`` is not affected.
    """

    event_class: type[E]

    @property
    def event(self) -> E:
        return self.event_class.from_payload(self.payload)


# What the dispatcher calls. ``subscribe`` wraps a handler that takes a ``Delivered``.
EventHandler = Callable[[StoredEvent], None]


def _declared(event_type: str) -> bool:
    """Whether a ``DomainEvent`` subclass of this process has ``event_type``. The classes of every module that records
    events are imported when the application is composed, so what is not found here was recorded by another release."""
    pending: list[type[DomainEvent]] = [DomainEvent]
    while pending:
        event = pending.pop()
        if getattr(event, "event_type", None) == event_type:
            return True
        pending.extend(event.__subclasses__())
    return False


class EventHandlers:
    """Subscriptions from event types to handlers, registered at composition."""

    def __init__(self) -> None:
        self._handlers: dict[str, list[tuple[str, EventHandler]]] = {}
        self._classes: dict[str, type[DomainEvent]] = {}
        self._slow: set[str] = set()

    def subscribe[E: DomainEvent](
        self, event: type[E], name: str, handler: Callable[[Delivered[E]], None], *, slow: bool = False
    ) -> None:
        """Run ``handler`` with a ``Delivered[E]`` for every stored ``event``; a ``StoredEvent`` handler fits too.

        With ``slow`` the event's type is slow, for every handler of it (``is_slow``).

        Raises ``TypeError`` for a field of a type a payload cannot hold, and ``ValueError`` for a malformed event
        type or handler name, a name already subscribed to that event, or a second class for one event type (each
        handler of either would get the other's events).
        """
        if not _EVENT_TYPE.fullmatch(event.event_type):
            raise ValueError(f"event_type must look like 'module.fact': {event.event_type!r}")
        if not _HANDLER_NAME.fullmatch(name):
            raise ValueError(f"invalid handler name: {name!r}")
        _readers(event)  # a field type events cannot hold fails here, at composition, not when an event is delivered
        first = self._classes.get(event.event_type, event)
        if first is not event:
            raise ValueError(f"two event classes are named {event.event_type}: {first.__name__} and {event.__name__}")
        self._classes[event.event_type] = event
        existing = self._handlers.setdefault(event.event_type, [])
        if any(n == name for n, _ in existing):
            raise ValueError(f"handler {name!r} is already subscribed to {event.event_type}")

        def deliver(stored: StoredEvent) -> None:
            handler(
                Delivered(
                    id=stored.id,
                    event_type=stored.event_type,
                    payload=stored.payload,
                    occurred_at=stored.occurred_at,
                    attempts=stored.attempts,
                    event_class=event,
                )
            )

        existing.append((name, deliver))
        if slow:
            self._slow.add(event.event_type)

    def knows(self, event_type: str) -> bool:
        """Whether this release knows ``event_type``: a handler is subscribed to it, or a class declares it (an event
        may have no handler). One it does not know was recorded by another release."""
        return event_type in self._handlers or _declared(event_type)

    def is_slow(self, event_type: str) -> bool:
        """Whether a handler of ``event_type`` is slow. A type nobody subscribes to is not."""
        return event_type in self._slow

    def slow_types(self) -> list[str]:
        """The types with a slow handler, sorted."""
        return sorted(self._slow)

    def for_type(self, event_type: str) -> list[tuple[str, EventHandler]]:
        return list(self._handlers.get(event_type, ()))
