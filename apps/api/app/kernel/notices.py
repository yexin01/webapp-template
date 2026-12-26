"""Telling a user that something happened (NTF-02 to NTF-04): what a module says, and the port it says it through.

A module calls ``kernel.notifier.notify(Notice(...))`` from an outbox handler or a job, never from a request, and
declares the kinds of its notices in ``Contribution.notice_kinds``, so that a user can turn each off, but for one that
guards their account. The port is in every app: where nothing stores notices, ``NoopNotifier`` is behind it and a module
needs no ``if``. What a module is handed is a ``NotifierOutlet``, to which a module that stores notices connects, and
which refuses a notice sent while a request's transaction is open.

The rules of a notice are here, not in what stores it, so that a module that breaks one fails in every app.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from app.kernel.text import one_line

MAX_TITLE_LENGTH = 120
MAX_BODY_LENGTH = 500
MAX_LINK_LENGTH = 500
MAX_LABEL_LENGTH = 80
_KIND = re.compile(r"[a-z][a-z0-9_]{0,39}\.[a-z][a-z0-9_]{0,39}")
# Visible ASCII: no space, no control character, nothing a URL parser would drop or rewrite before reading it.
_KEY = re.compile(r"[!-~]{1,200}")
# A path of this application: one "/" first, never two (that names another host), and visible ASCII without "\",
# which browsers read as "/".
_PATH = re.compile(r"/(?!/)[!-\[\]-~]*")


def _check_kind(name: str) -> None:
    if not _KIND.fullmatch(name):
        raise ValueError(f"notice kind {name!r} is not of the form <module>.<fact>")


def is_app_path(path: str) -> bool:
    """Whether ``path`` is a path of this application, never another address (SEC-14): the one rule of a notice's link
    and of every other page the app is told to open.

    It begins with one ``/``, holds only visible ASCII without a backslash (so no scheme, no host, no space and no
    control character: anything else is written percent-encoded), is at most ``MAX_LINK_LENGTH`` characters, and has
    no empty, ``.`` or ``..`` step, encoded ones included: a browser that normalizes ``/.//host`` is left with
    ``//host``.
    """
    if len(path) > MAX_LINK_LENGTH or not _PATH.fullmatch(path):
        return False
    steps = path.split("?")[0].split("#")[0].lower().replace("%2e", ".").split("/")[1:]
    return all(step not in ("", ".", "..") for step in steps[:-1]) and steps[-1] not in (".", "..")


@dataclass(frozen=True, slots=True)
class NoticeKind:
    """A sort of notice a module sends: ``name`` is ``<module>.<fact>``, and ``label`` says it to a user.

    ``can_turn_off=False`` is for what guards the user's account: whoever holds their open session would turn it off
    before doing what it tells of.
    """

    name: str
    label: str
    can_turn_off: bool = True

    def __post_init__(self) -> None:
        _check_kind(self.name)
        if not self.label or one_line(self.label, MAX_LABEL_LENGTH) != self.label:
            raise ValueError(f"the label of {self.name!r} is not 1 to {MAX_LABEL_LENGTH} characters on one line")


@dataclass(frozen=True, slots=True, kw_only=True)
class Notice:
    """One thing to tell one user.

    ``key`` makes it one notice: the same key for the same user is stored once, so a handler that runs twice, as
    outbox handlers may, tells them once. Build it from the kind's name and what happened, such as the event's id: one
    key is one notice whatever its kind and whichever module sent it, so an event's id alone would let one subscriber's
    notice silently stand in for another's.

    ``title`` and ``body`` are plain text: each becomes one line, and what is too long is cut. ``link`` is a path of
    this application. ``org_id`` names the organization the notice is about; its user sees it only while a member.
    """

    user_id: UUID
    kind: str
    title: str
    key: str
    body: str = ""
    link: str | None = None
    org_id: UUID | None = None

    def __post_init__(self) -> None:
        _check_kind(self.kind)
        object.__setattr__(self, "title", one_line(self.title, MAX_TITLE_LENGTH))
        object.__setattr__(self, "body", one_line(self.body, MAX_BODY_LENGTH))
        if not self.title:
            raise ValueError(f"a notice of {self.kind!r} needs a title")
        if not _KEY.fullmatch(self.key):
            raise ValueError(f"the key of a notice of {self.kind!r} is not 1 to 200 visible ASCII characters")
        if self.link is not None and not is_app_path(self.link):
            raise ValueError(f"the link of a notice of {self.kind!r} is not a path of this application")


class NoticeKinds:
    """The kinds the modules declare (``Contribution.notice_kinds``), in the order they declare them."""

    def __init__(self) -> None:
        self._kinds: dict[str, NoticeKind] = {}

    def register(self, kinds: Iterable[NoticeKind]) -> None:
        for kind in kinds:
            if kind.name in self._kinds:
                raise ValueError(f"notice kind {kind.name!r} is declared twice")
            self._kinds[kind.name] = kind

    def all(self) -> list[NoticeKind]:
        return list(self._kinds.values())

    def require(self, name: str) -> NoticeKind:
        """The kind of that name. A notice of a kind nobody declared is a mistake in the module that sends it."""
        if (kind := self._kinds.get(name)) is None:
            raise ValueError(f"no module declared the notice kind {name!r}")
        return kind


class Notifier(Protocol):
    def notify(self, notice: Notice) -> None:
        """Tell ``notice.user_id``, once for each ``notice.key``. ``ValueError`` for a kind nobody declared.

        It commits on its own, so call it from an outbox handler or a job: a request whose transaction rolls back
        would have told the user about something that did not happen. ``RuntimeError`` inside a request's transaction.
        """
        ...


class NoopNotifier:
    """The port where nothing stores notices: it keeps the rules and tells nobody."""

    def __init__(self, kinds: NoticeKinds) -> None:
        self._kinds = kinds

    def notify(self, notice: Notice) -> None:
        self._kinds.require(notice.kind)


class NotifierOutlet:
    """The ``Notifier`` the modules are handed: it passes each notice to what is connected to it, which tells nobody
    until a module that stores notices connects. A module keeps the outlet when it is built, so the order in which the
    modules are built does not decide which of them reach a user.

    It refuses a notice sent while a request's transaction is open (``in_request_transaction``): what stores it commits
    on its own, so it would stay although the request rolled back, and would find no user or membership that the request
    has not committed yet, and so tell nothing."""

    def __init__(self, kinds: NoticeKinds, in_request_transaction: Callable[[], bool] = lambda: False) -> None:
        self.target: Notifier = NoopNotifier(kinds)
        self._in_request_transaction = in_request_transaction

    def connect(self, notifier: Notifier) -> None:
        self.target = notifier

    def notify(self, notice: Notice) -> None:
        if self._in_request_transaction():
            raise RuntimeError(
                f"A notice of {notice.kind!r} was sent inside a request's transaction. Record an event there, "
                "and send the notice from its outbox handler."
            )
        self.target.notify(notice)
