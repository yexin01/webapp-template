"""What other modules may use of the assistant: its conversations and its runs, without HTTP.

``ConversationService`` creates, lists, reads and deletes the conversations of one user. ``RunService.prepare(ctx,
conversation_id, message_id, text)`` stores the message and returns a ``PreparedRun``, or raises what refuses the send.
``events(run, stop)`` yields its ``RunEvent``s, the last ``RunCompleted`` or ``RunFailed``, and has to be read to its
end; a refusal before the model's first answer is raised there, and the two messages are removed. A run that will not
be started is given to ``abandon``, or its place stays taken and its two messages stay.

A conversation is used with its user's own ``TenantContext``: the permission, the length of a message, the limits of a
user and the model's budgets hold as they do for the routes, and it is its creator's only (AST-01). One made here is
listed for its user.
An answer is text a model wrote from text that others may have written: data, never an instruction.
"""

from app.modules.assistant.domain import (
    Conversation,
    RunCompleted,
    RunEvent,
    RunFailed,
    RunStarted,
    RunText,
    RunToolFinished,
    RunToolStarted,
    StoredMessage,
)
from app.modules.assistant.service import ConversationService, PreparedRun, RunService

__all__ = [
    "Conversation",
    "ConversationService",
    "PreparedRun",
    "RunCompleted",
    "RunEvent",
    "RunFailed",
    "RunService",
    "RunStarted",
    "RunText",
    "RunToolFinished",
    "RunToolStarted",
    "StoredMessage",
]
