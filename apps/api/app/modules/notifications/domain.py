"""What a notification is, how long one is kept, and how many unread ones are counted (NTF-05, NTF-06).

What a module may say in one is the kernel's rule (``app.kernel.notices``), so that it holds in every app.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

# The unread are counted up to here, and said to be "more" beyond: a count past it tells a reader nothing new, and
# counting every one would cost more the longer a user stays away.
MAX_COUNTED = 99
# By the age of the notification: a read one is deleted after KEEP_READ, any one after KEEP.
KEEP_READ = timedelta(days=90)
KEEP = timedelta(days=365)


@dataclass(frozen=True, slots=True)
class Notification:
    id: UUID
    kind: str
    title: str
    body: str
    link: str | None
    # The organization it is about, by its Clerk ID; None when it is about the user alone.
    org_id: str | None
    created_at: datetime
    read_at: datetime | None


@dataclass(frozen=True, slots=True)
class Unread:
    count: int  # at most MAX_COUNTED
    more: bool  # there are more than MAX_COUNTED

    @classmethod
    def of(cls, found: int) -> Unread:
        """From a count that stopped at ``MAX_COUNTED + 1``."""
        return cls(min(found, MAX_COUNTED), found > MAX_COUNTED)


@dataclass(frozen=True, slots=True)
class Preference:
    """A kind that a user can turn off, and whether this one still wants it."""

    kind: str
    label: str
    enabled: bool
