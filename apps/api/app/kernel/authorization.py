"""Deny-by-default authorization (TEN-02).

Authorization answers "may this actor do this in this tenant?". Whether the
actor has paid for a feature is a separate question, which authorization does
not answer.

Each module declares its own permissions next to its domain rules. A
permission lists exactly where it is granted: in the personal context, and to
which organization roles. Anything not listed is denied, so a new permission is
never granted implicitly. A module registers a permission by defining it in its
``domain.py``: startup refuses any other, whether a route or anything else a
module offers declares it (``app.bootstrap.registered_permissions``).

Every route declares what authorizes it (``app.kernel.http.auth.requires``): a
``Permission``, or one of the ``Access`` kinds for routes no permission governs.
The declaration is checked once the route completes, against what the request
did, and a request that did not meet it fails closed (a 500) instead of serving
every caller. What it wrote through the request transaction
(``request_transaction``) is rolled back, what it wrote after a membership
refresh included: a refresh commits only the work before it
(``Transactions.release``). What meets a declaration:

- a ``Permission`` must have been evaluated and granted in the context the
  route's path fits: the personal context on a path without ``{org_id}``, the
  organization context of that ``{org_id}`` on a path with one. A context of
  that kind and organization must also have been resolved for the request, so a
  context built by hand for an organization the request never resolved, which
  no membership check stands behind, does not meet a declaration. Only the kind
  and the organization are compared, not the role or the user: one built by
  hand in the resolved organization passes, as a use case asking again with the
  role it locked must;
- ``ANY_MEMBER`` needs the organization context of the path's ``{org_id}``
  resolved, which verifies the membership;
- ``OPERATOR`` needs a grant of the operator policy;
- ``OWN_ACCOUNT`` needs nothing beyond the sign-in.

What the request did is noted where it happens: ``is_allowed`` notes each
evaluation, the context resolver ``note_context``, the operator policy
``note_operator_grant``. Each is a no-op outside a request's recording. A
request has one recording, opened by whichever comes first: the sign-in, or
the route's declaration.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from enum import StrEnum

from app.kernel.errors import ForbiddenError
from app.kernel.tenancy import ContextKind, Role, TenantContext

_NAME = re.compile(r"^[a-z][a-z0-9_]*:[a-z][a-z0-9_]*$")


@dataclass(frozen=True, slots=True)
class Permission:
    """One action, and the contexts and roles in which it is granted.

    ``name`` is ``<resource>:<verb>``; it is also the action recorded in the
    audit log.
    """

    name: str
    personal: bool
    org_roles: frozenset[Role] = field(default_factory=frozenset)

    def __post_init__(self) -> None:
        if not _NAME.fullmatch(self.name):
            raise ValueError(f"permission name must look like 'resource:verb': {self.name!r}")


class Access(StrEnum):
    """Who may call a route that no ``Permission`` governs."""

    OWN_ACCOUNT = "own account"  # any signed-in caller, on their own data in the personal context
    ANY_MEMBER = "any member"  # any member of the organization in the path, whatever the role
    OPERATOR = "operator"  # an operator on the allowlist, which the use case checks


@dataclass(frozen=True, slots=True)
class Evaluation:
    """One ``is_allowed`` call: the permission, the context it was asked in, and the answer."""

    permission: str
    kind: ContextKind
    external_org_id: str | None  # the organization of an organization context; None for the personal one
    granted: bool

    def fits(self, org: str | None) -> bool:
        """Whether the context belongs to a path naming organization ``org`` (None: a path naming none)."""
        if org is None:
            return self.kind is ContextKind.PERSONAL
        return self.kind is ContextKind.ORGANIZATION and self.external_org_id == org


class EvaluationRecord(set[str]):
    """What one request did that its declaration is checked against (``unmet``).

    As a set it holds the names of the permissions ``is_allowed`` evaluated. It also keeps each distinct evaluation
    with its context and answer, the kind and organization of each distinct context resolved for the request, and
    whether the operator policy granted.
    """

    def __init__(self) -> None:
        super().__init__()
        self.evaluations: list[Evaluation] = []
        self.contexts: list[tuple[ContextKind, str | None]] = []
        self.operator_granted = False

    def unmet(self, requirement: Permission | Access, org: str | None) -> str | None:
        """Why the request did not meet ``requirement``, or None when it did.

        ``org`` is the ``{org_id}`` of the path the request was served on, None when the path has none.
        """
        if isinstance(requirement, Permission):
            return self._unmet_permission(requirement.name, org)
        if requirement is Access.ANY_MEMBER and (ContextKind.ORGANIZATION, org) not in self.contexts:
            return (
                f"A route declares {requirement.value!r} but resolved no organization context for the organization "
                "in its path. Depend on AuthDeps.organization."
            )
        if requirement is Access.OPERATOR and not self.operator_granted:
            return (
                f"A route declares {requirement.value!r} but the operator policy never granted the caller. "
                "Apply the policy, and refuse a caller it does not permit."
            )
        return None

    def _unmet_permission(self, name: str, org: str | None) -> str | None:
        if name not in self:
            return f"A route declares {name} but nothing evaluated it. Call authorize()."
        granted = [e for e in self.evaluations if e.permission == name and e.granted]
        if not granted:
            return (
                f"A route declares {name} but every evaluation of it was a refusal, and the route went on. "
                "Call authorize(), or refuse the caller when is_allowed() says no."
            )
        if not any(e.fits(org) for e in granted):
            where = "the personal context" if org is None else "the organization context of its path"
            return (
                f"A route declares {name} but it was granted only in a context that does not fit the route's path. "
                f"Evaluate it in {where}."
            )
        path_context = (ContextKind.PERSONAL, None) if org is None else (ContextKind.ORGANIZATION, org)
        if path_context not in self.contexts:
            resolver = "AuthDeps.personal" if org is None else "AuthDeps.organization"
            return (
                f"A route declares {name} and it was granted in a context the request never resolved. "
                f"Evaluate it in the context {resolver} returns, not in one built by hand."
            )
        return None


_record: ContextVar[EvaluationRecord | None] = ContextVar("authorization_record", default=None)


@contextmanager
def recording_evaluations() -> Iterator[EvaluationRecord]:
    """The record of what the request does in the context entered, as the block runs.

    Read it as the set of the names of the permissions ``is_allowed`` evaluated. Sync dependencies and endpoints
    run in a copy of the context, so a variable set there is lost: the notes below add to this one record instead.
    Within a recording already open, the block reads and adds to that record, and leaves it open: the request keeps
    one record, whichever of its dependencies opened it first.
    """
    if (open_record := _record.get()) is not None:
        yield open_record
        return
    record = EvaluationRecord()
    token = _record.set(record)
    try:
        yield record
    finally:
        _record.reset(token)


def note_context(ctx: TenantContext) -> None:
    """Note that the context resolver resolved ``ctx`` for this request: a declaration is met only in a context
    resolved for the request (``Access.ANY_MEMBER``, and a ``Permission`` in the context of the path)."""
    record = _record.get()
    if record is not None:
        resolved = (ctx.kind, ctx.external_org_id)
        if resolved not in record.contexts:
            record.contexts.append(resolved)


def note_operator_grant(granted: bool = True) -> bool:
    """Note that the operator policy granted the caller, for the route that declares ``Access.OPERATOR``.

    A policy wraps its answer, ``return note_operator_grant(allowed)``: only a grant is noted, and the answer
    comes back unchanged. Called with no answer, it notes a grant.
    """
    record = _record.get()
    if granted and record is not None:
        record.operator_granted = True
    return granted


def _user_holds(ctx: TenantContext, permission: Permission) -> bool:
    """Whether the context's kind and role grant it, whatever a key names."""
    if ctx.kind is ContextKind.PERSONAL:
        return permission.personal
    return ctx.role is not None and ctx.role in permission.org_roles


def is_allowed(ctx: TenantContext, permission: Permission) -> bool:
    # A key narrows what its user may do to the permissions it names, wherever the question is asked (KeyGrant).
    granted = _user_holds(ctx, permission) and (ctx.scopes is None or permission.name in ctx.scopes)
    record = _record.get()
    if record is not None:
        record.add(permission.name)
        evaluation = Evaluation(permission.name, ctx.kind, ctx.external_org_id, granted)
        if evaluation not in record.evaluations:  # a route that asks once per item adds one entry, not one per call
            record.evaluations.append(evaluation)
    return granted


def authorize(ctx: TenantContext, permission: Permission) -> None:
    if is_allowed(ctx, permission):
        return
    # An operation can ask for more than the scope its route declares, so the key's owner is told which is missing;
    # not where the user may not do it either, since a key with that scope could not be made.
    if ctx.scopes is not None and permission.name not in ctx.scopes and _user_holds(ctx, permission):
        raise ForbiddenError(f"This key does not have the scope {permission.name}.")
    raise ForbiddenError()


ALL_ROLES: frozenset[Role] = frozenset(Role)
ADMIN_ONLY: frozenset[Role] = frozenset({Role.ADMIN})
