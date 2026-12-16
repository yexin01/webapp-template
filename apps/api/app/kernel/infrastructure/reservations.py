"""The request threads that bounded external work may hold at once (ADR-0003).

A call that holds a request thread until a provider answers must be capped by a concurrency setting, and
the cap declared as a ``Reservation``: the database keeps those threads out of the budget for threads
waiting for a connection, so a scoped request always finds a thread for its next hop. A module declares
its reservations in ``<module>_reservations`` in its ``settings.py``; ``app.settings`` adds them up, and
``tests/architecture/test_settings.py`` fails a ``*_max_concurrent_*`` setting that no reservation names.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Reservation:
    """The request threads one bounded kind of external work may hold at once, and why.

    ``setting`` is the environment variable that sizes it, in upper case as in ``.env.example``: the
    startup refusal names it, and the architecture test matches it to each ``*_max_concurrent_*``
    setting. It is ``None`` for a reservation that no single setting sizes: the refusal then names
    ``reason`` instead. ``threads`` is the most the work may hold; 0 declares a bound that holds no
    request thread, and ``reason`` says why.
    """

    setting: str | None
    threads: int
    reason: str

    def __post_init__(self) -> None:
        if self.threads < 0:
            raise ValueError(f"A reservation holds at least 0 threads, not {self.threads}: {self.reason}")
        if self.setting is not None and self.setting != self.setting.upper():
            raise ValueError(f"A reservation names its setting in upper case, as .env.example does: {self.setting}")
