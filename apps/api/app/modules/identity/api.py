"""What other modules may use of identity: the events it publishes (ADR-0003), and the ID of a user it knows."""

# pack:api-keys:start
from typing import Protocol
from uuid import UUID

# pack:api-keys:end
from app.modules.identity.domain import UserDeleted

__all__ = ["UserDeleted"]
# pack:api-keys:start


class KnownUsers(Protocol):
    def id_of(self, external_user_id: str) -> UUID | None:
        """This application's ID of the user whom the identity provider names ``external_user_id``, deleted or not;
        None for one it has never seen. Read as system work, for what an operator does about a user."""
        ...


__all__ += ["KnownUsers"]
# pack:api-keys:end
