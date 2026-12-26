"""PostgreSQL connections, role-scoped transactions, and request-scoped
transactions (DEC-008).

Every transaction first switches to a non-privileged role (``app_api`` or
``app_worker``) and sets the transaction-local tenant context that row-level
security reads. Role, statement timeout (and the idle-in-transaction limit,
when configured), and context are set in a single statement, because each
statement is a network round trip to the database.

**Two pools.** ``app_api`` work and ``app_worker`` work use separate
connection pools. A request-scoped transaction holds one ``app_api``
connection for most of a request. If that request needs a worker transaction
(a rate-limit counter, a membership refresh), the worker connection comes
from the other pool. So requests holding API connections can never starve the
pool they are waiting on.

**Request-scoped transactions.** Routes that only touch the database can opt
in (see ``app.kernel.http.request_scope``). Inside the scope, every
``app_api`` block joins one transaction, and the context is re-applied only
when it changes. That folds identity lookup, membership check, and the data
query into a single transaction. Semantics:

- a block that raises rolls the request transaction back;
- the transaction commits when the request ends, before the response is sent,
  if the handler returned or raised a ``DomainError``; any other error rolls
  it back;
- a block whose transaction can no longer commit (a caught statement error,
  a lost connection) fails instead of ending as a success;
- ``release()`` commits early, before slow external calls. The scope goes
  on: the next block opens a new transaction in it, which the end of the
  request commits or rolls back by the same rules;
- ``app_worker`` blocks never join; they always commit on their own;
- a block that runs after its request has ended, in a context copied
  inside the request (a task or thread it started), is no part of it: it
  runs as an ordinary transaction.

**Faults** (ARCH-07, §16.4; found by the DEC-001 proof):

- Every round trip has a client-side deadline (``BoundedConnection``), because
  ``statement_timeout`` is enforced by the server and cannot end a call when
  the server, or a pooler in front of it, stops responding.
- A pooled connection that died while idle (after a pooler restart or a
  failover) fails on its first round trip, before any work has run. The
  transaction is then started again on another connection.
- A session the server ends for idling in a transaction too long
  (``idle_in_transaction_session_timeout``), or for outliving
  ``transaction_timeout``, is a lost connection like any other: a 503, and
  nothing committed.

**The login role** (DEC-008). Every transaction switches to ``app_api`` or
``app_worker``, but a query can switch back with ``set_config('role', ...)`` and
is then whoever the connection logged in as. In preview and production the
first transaction of the process therefore checks that login role once, and
every transaction after it fails with a 503 while it is a superuser, has
BYPASSRLS, or owns the app tables (the migration role does). Local
development and tests may log in as a superuser.
"""

from __future__ import annotations

import contextvars
import functools
import logging
import math
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator, Mapping
from contextlib import ExitStack, contextmanager
from typing import TypeVar
from uuid import UUID

import psycopg
from psycopg import sql
from psycopg.abc import PQGen
from psycopg.pq import TransactionStatus
from psycopg.rows import TupleRow
from psycopg_pool import ConnectionPool, PoolTimeout

from app.kernel.errors import DependencyUnavailableError, DomainError
from app.kernel.events import DomainEvent
from app.kernel.infrastructure.store import (
    describe_login_role,
    insert_audit_entry,
    insert_outbox_event,
    lock_my_membership,
)
from app.kernel.ports import AuditEntry, Clock
from app.kernel.tenancy import Role, TenantContext

API_ROLE = "app_api"
WORKER_ROLE = "app_worker"
# Every transaction sets all of these, so no context can leak between blocks.
CONTEXT_KEYS = ("app.clerk_user_id", "app.user_id", "app.org_id")
_SET_CONFIG = sql.SQL("set_config(%s, %s, true)")

RV = TypeVar("RV")

DATABASE_UNAVAILABLE = "The database is temporarily unavailable."
UNSAFE_LOGIN_ROLE = (
    "The database login role can skip row-level security. Set DATABASE_URL to the app_login role "
    "(run pnpm db:api-login with the migration connection) and redeploy."
)
_PSYCOPG_WAIT_INTERVAL = 0.1  # psycopg's default; how often a wait wakes to notice interrupts

# The errors that mean the server ended the session: the caller gets a 503, and nothing committed. psycopg reports
# most of them as OperationalError (a lost connection, a restart, pg_terminate_backend, the idle-session timeout).
# It files two timeouts under InternalError instead, although the server has closed the session after either: a
# session idle in a transaction past idle_in_transaction_session_timeout (25P03), and a transaction that outlived
# transaction_timeout (25P04, PostgreSQL 17). Both leave the connection closed and the transaction rolled back, so
# they belong here. Without them, a timeout set on a role or a database, by a host, or by
# DATABASE_IDLE_IN_TRANSACTION_TIMEOUT_MS would surface as an unhandled error (a 500) instead of a retryable 503.
_SESSION_LOST = (
    psycopg.OperationalError,
    psycopg.errors.IdleInTransactionSessionTimeout,
    psycopg.errors.TransactionTimeout,
)

# Threads the HTTP server runs blocking work on (AnyIO's default, set explicitly
# at startup). Request connections are bounded against it; see ``Database``.
REQUEST_THREADS = 40

# What runs read-only in this context, named for the error a write raises; None outside ``read_only_transactions``.
_READ_ONLY_WORK: contextvars.ContextVar[str | None] = contextvars.ContextVar("read_only_work", default=None)

logger = logging.getLogger(__name__)


class ReadOnlyTransactionError(RuntimeError):
    """Work run in ``read_only_transactions`` tried to write, and PostgreSQL refused it (SQLSTATE 25006).

    A bug in that work, not an outcome a client can act on, so it is no ``DomainError``: the API answers 500, and the
    transaction is rolled back, so nothing it did is committed.
    """


def _refused_write(work: str) -> ReadOnlyTransactionError:
    return ReadOnlyTransactionError(f"{work} tried to write to the database, but its transactions are read-only.")


@contextmanager
def read_only_transactions(work: str) -> Iterator[None]:
    """Run the body with every transaction it opens read-only, on either pool: for work that must never write.

    The setup statement sets ``transaction_read_only``, transaction-local like the rest of it, so a transaction-mode
    pooler is not affected and no extra round trip is made. PostgreSQL then refuses every write (a table, a sequence,
    a row lock) and any attempt to make the transaction writable again. A write raises ``ReadOnlyTransactionError``,
    which names ``work``. Transactions opened before or after, such as those that count a request or update the
    identity mirror, are not affected. A block cannot join a request transaction that was begun outside it
    (``Database.transaction``).

    The block is a context variable, so it covers the thread that entered it and work handed to another thread with
    its context (starlette's ``run_in_threadpool``, ``asyncio.to_thread``, ``contextvars.copy_context().run``), but
    not work on a thread given no context (``threading.Thread``, ``ThreadPoolExecutor.submit``,
    ``loop.run_in_executor``): database work there is not read-only. Nor does it stop work outside the database, such
    as a call to a provider.
    """
    token = _READ_ONLY_WORK.set(work)
    try:
        yield
    finally:
        _READ_ONLY_WORK.reset(token)


# pack:app-search:start
# The statement timeout asked for in this context, in milliseconds; None outside ``statement_timeout``.
_STATEMENT_TIMEOUT_MS: contextvars.ContextVar[int | None] = contextvars.ContextVar("statement_timeout_ms", default=None)


@contextmanager
def statement_timeout(milliseconds: int) -> Iterator[None]:
    """Run the body with a shorter statement timeout in every transaction it opens, on either pool: for a read that
    must not hold its caller up, such as one source of a search (FIND-05).

    The setup statement sets it, transaction-local like the rest of it, so no extra round trip is made and nothing
    outlives the transaction. It is never longer than ``DATABASE_STATEMENT_TIMEOUT_MS``, nor than the timeout of a
    block around this one. The server cancels a statement that runs longer (SQLSTATE 57014), and the transaction
    then ends as one whose database is unavailable does (``DependencyUnavailableError``, nothing committed): the
    caller decides what that means. The client-side deadline of a round trip stays the configured one, so a server
    that stops responding is given up on no sooner than elsewhere.

    The block is a context variable, as ``read_only_transactions`` is: it covers the thread that entered it and work
    handed to another thread with its context, not work on a thread given no context. Inside a request transaction
    the timeout holds for the blocks opened inside it only, but a cancelled statement there rolls the whole request
    back: bound a read that may fail in a transaction of its own.
    """
    if milliseconds < 1:
        raise ValueError("A statement timeout is at least one millisecond.")
    outer = _STATEMENT_TIMEOUT_MS.get()
    token = _STATEMENT_TIMEOUT_MS.set(milliseconds if outer is None else min(milliseconds, outer))
    try:
        yield
    finally:
        _STATEMENT_TIMEOUT_MS.reset(token)


# pack:app-search:end
# pack:import-export:start
# Whether this context must not commit the request transaction early: inside ``keeping_the_request_transaction``.
_KEPT: contextvars.ContextVar[bool] = contextvars.ContextVar("request_transaction_kept", default=False)


@contextmanager
def keeping_the_request_transaction() -> Iterator[None]:
    """Run the body with ``release()`` refused (``RuntimeError``): for work that the request transaction must commit all
    of or none of, such as the rows of an import (CSV-05). A release would commit what was written so far."""
    token = _KEPT.set(True)
    try:
        yield
    finally:
        _KEPT.reset(token)


# pack:import-export:end
# How long a thread of the pass after a response waits for a connection, in all: for one of the places the pass may
# use (``Database.keeping_a_worker_connection_free``) and then in the pool. It is no request thread, so it can wait far
# longer than the connect timeout: the outcome of a handler that has run is then recorded, and it does not run again.
PASS_CONNECTION_WAIT_SECONDS = 60.0

# The attribute that ``off_the_request_threads`` (``app.kernel.http.own_threads``, which this layer cannot import) sets
# on a thread for work that no request thread is held for.
_NO_REQUEST_THREAD = "takes_no_request_thread"


class _Turns:
    """``places`` to hold, given to the threads that wait in the order they asked.

    ``threading.Semaphore`` lets a thread that gives a place back take it again before the one it woke has run, so a
    thread that opens one transaction after another, as a run over a backlog does, can keep another waiting until it
    gives up. Here a place that is given back goes to whoever has waited longest, and is never free while one waits.
    """

    def __init__(self, places: int) -> None:
        self._free = places
        self._lock = threading.Lock()
        self._waiting: deque[threading.Event] = deque()

    def acquire(self, *, timeout: float) -> bool:
        """Take a place, waiting ``timeout`` seconds for one at most; False if none came."""
        with self._lock:
            if self._free and not self._waiting:
                self._free -= 1
                return True
            turn = threading.Event()
            self._waiting.append(turn)
        turn.wait(timeout)
        with self._lock:
            if turn.is_set():  # also when it was handed over just as the wait ended
                return True
            self._waiting.remove(turn)
            return False

    def release(self) -> None:
        with self._lock:
            if self._waiting:
                self._waiting.popleft().set()
            else:
                self._free += 1


class UnsafeLoginRoleError(DependencyUnavailableError):
    """The login role could skip row-level security in a query that switches role, so no database work runs."""

    default_message = UNSAFE_LOGIN_ROLE


class BoundedConnection(psycopg.Connection[TupleRow]):
    """A connection whose every round trip has a client-side deadline (ARCH-07).

    psycopg sends every round trip (execute, fetch, commit, rollback) through
    ``wait``. Past the deadline the request is still in flight, so the
    connection is closed, the caller gets ``OperationalError`` (a 503), and
    the pool replaces the connection. The server then discards any open
    transaction, except that a ``COMMIT`` it had already applied stays
    committed: after a deadline on ``COMMIT``, the outcome is unknown.
    """

    round_trip_timeout: float = 15.0  # set per pool by ``Database``

    def wait(self, gen: PQGen[RV], interval: float = _PSYCOPG_WAIT_INTERVAL, timeout: float | None = None) -> RV:
        if timeout is not None:
            # psycopg's own timed waits (``notifies``) expect its timeout error and a usable connection.
            return super().wait(gen, interval, timeout)
        deadline = self.round_trip_timeout
        started = time.monotonic()
        try:
            return super().wait(gen, interval, deadline)
        except psycopg.OperationalError as exc:
            if time.monotonic() - started < deadline:
                raise
            self.close()
            raise psycopg.OperationalError(f"No response from the database within {deadline:g} s.") from exc


class Database:
    """Lazily opened, concurrency-safe connection pools (one per process).

    **The thread budget.** A scoped request holds an ``app_api`` connection
    across several threadpool hops, and needs a thread for each. Request
    threads that block outside a request scope must therefore never fill the
    threadpool, or the holders they wait for cannot finish::

        scoped holders + connection waiters + bounded external work <= request_threads

    - Scoped holders: at most ``api_pool_size`` scoped requests are admitted.
    - Bounded external work: ``reserved_threads``, the threads that calls
      capped by their own concurrency limits may hold until their provider
      answers, such as other providers' calls and Clerk membership reads and
      key-set lookups (``app.settings.reserved_request_threads``).
    - Connection waiters: at most
      ``request_threads - api_pool_size - reserved_threads`` request threads
      may wait for a connection outside a request scope at once, for
      ``app_api`` and ``app_worker`` connections together; past that, a call
      fails at once with a 503, holding no thread. A scoped request that gave
      its place back (``release()``) and waits for one again before its next
      block counts as an ``app_api`` connection waiter while it waits.

    A thread that is no request thread takes none of them away, so it takes
    no waiter place and is never refused one: it waits in the pool's queue
    with the others, in the order they came. What started it bounds how many
    there are.

    - The threads of the pass after a response
      (``keeping_a_worker_connection_free``) wait for
      ``PASS_CONNECTION_WAIT_SECONDS`` in all.
    - A module's own threads (those of ``run_apart``, which
      ``OwnThreads`` uses, or one it starts itself) and the readiness
      check, which say so (``off_the_request_threads``), wait for the
      connect timeout, as a request thread with a place does.

    Not counted:

    - threads using a connection they took outside a request scope: each of
      their round trips ends within the client-side deadline
      (``BoundedConnection``);
    - blocking work that no concurrency limit caps, which can delay a
      holder's next hop while it runs: operator diagnostics (trusted callers),
      and Clerk key-set lookups while no usable key set is cached. Every token
      then waits for the fetch, so no new scoped request is admitted before it
      ends;
    - cron job runs over HTTP: each job runs once at a time (``JobGuard``), so
      they hold at most one thread per registered job. They take no waiter
      place either (``off_the_request_threads``).

    Within the connection waiters' budget, each pool's waiters may take
    every place except those kept for the other pool: as many as the other
    pool has connections, but never more than half the budget. A burst of
    short worker transactions (rate limits, on a pool still opening its
    connections) is therefore served, not refused, while places are free.
    When one pool stalls (its connections held across slow calls, its
    callers queueing), only its own excess callers fail fast: calls on the
    other pool still find the places kept for it.
    """

    def __init__(
        self,
        conninfo: str,
        *,
        api_pool_size: int,
        worker_pool_size: int,
        connect_timeout: float,
        statement_timeout_ms: int,
        idle_in_transaction_timeout_ms: int = 0,
        request_threads: int = REQUEST_THREADS,
        reserved_threads: int = 0,
        enforce_login_role: bool = False,
    ) -> None:
        self._conninfo = conninfo
        self._enforce_login_role = enforce_login_role
        self._login_role_problems: tuple[str, ...] | None = None  # None: not checked yet
        self._sizes = {API_ROLE: api_pool_size, WORKER_ROLE: worker_pool_size}
        self._connect_timeout = connect_timeout
        self._statement_timeout_ms = statement_timeout_ms
        self._idle_in_transaction_timeout_ms = idle_in_transaction_timeout_ms  # 0: not set
        # Longer than any statement the server allows, plus a connect timeout of slack.
        self.round_trip_timeout = statement_timeout_ms / 1000 + connect_timeout
        self.waiters_limit = max(1, request_threads - api_pool_size - reserved_threads)
        kept = {role: min(size, self.waiters_limit // 2) for role, size in self._sizes.items()}
        self.role_waiters_limits = {
            API_ROLE: max(1, self.waiters_limit - kept[WORKER_ROLE]),
            WORKER_ROLE: max(1, self.waiters_limit - kept[API_ROLE]),
        }
        self._waiters = threading.BoundedSemaphore(self.waiters_limit)
        self._role_waiters = {role: threading.BoundedSemaphore(n) for role, n in self.role_waiters_limits.items()}
        # See ``keeping_a_worker_connection_free``. The mark is the thread's and not a context variable: work run in a
        # context of its own (``run_unattributed``) stays marked.
        self._pass_limit, self._slow_limit = max(1, worker_pool_size - 1), max(1, worker_pool_size - 2)
        self._pass_places = _Turns(self._pass_limit)
        self._slow_places = _Turns(self._slow_limit)
        self._thread = threading.local()
        self._pools: dict[str, ConnectionPool[BoundedConnection]] = {}
        self._lock = threading.Lock()
        self._scope: contextvars.ContextVar[RequestScope | None] = contextvars.ContextVar(
            f"request_scope_{id(self)}", default=None
        )

    def _pool(self, role: str) -> ConnectionPool[BoundedConnection]:
        pool = self._pools.get(role)
        if pool is None:
            with self._lock:
                pool = self._pools.get(role)
                if pool is None:
                    pool = ConnectionPool(
                        self._conninfo,
                        connection_class=BoundedConnection,
                        configure=self._configure,
                        min_size=0,
                        max_size=self._sizes[role],
                        timeout=self._connect_timeout,
                        # A failed reconnect gives its slot back quickly, so the next call reconnects as
                        # soon as the database answers, not after a backoff that grows with the outage.
                        reconnect_timeout=max(1.0, self._connect_timeout),
                        # Transaction-mode poolers (e.g. Supabase's) do not
                        # support server-side prepared statements.
                        kwargs={
                            "prepare_threshold": None,
                            # libpq takes whole seconds; never round a short timeout down to 0 (no limit).
                            "connect_timeout": max(1, math.ceil(self._connect_timeout)),
                            # Keepalives notice a peer that vanished without closing the
                            # connection (a failover), so an idle pooled connection fails
                            # fast and is replaced instead of waiting out the deadline.
                            "keepalives": 1,
                            "keepalives_idle": 30,
                            "keepalives_interval": 10,
                            "keepalives_count": 3,
                        },
                        open=True,
                        name=role,
                    )
                    self._pools[role] = pool
        return pool

    def _configure(self, conn: BoundedConnection) -> None:
        conn.round_trip_timeout = self.round_trip_timeout

    def begin(
        self, stack: ExitStack, role: str, query: sql.Composed, params: list[str], *, give_up: float | None = None
    ) -> psycopg.Connection:
        """Check out a connection into ``stack``, open a transaction, and apply the setup statement.

        A connection that died while idle fails on its first round trip, before
        any work has run, so the next pooled connection is tried. Each dead one
        is discarded, so this ends after at most one attempt per pooled
        connection plus one on a new connection. A connection that timed out is
        closed, not broken, and is never retried.

        The pool's own wait is the connect timeout. With ``give_up`` (of
        ``time.monotonic()``) each attempt waits for what is left until then,
        so that replacing a dead connection gives no thread its wait anew.
        """
        pool = self._pool(role)
        for _ in range(pool.max_size + 1):
            attempt = ExitStack()
            conn: BoundedConnection | None = None
            try:
                wait = None if give_up is None else max(0.0, give_up - time.monotonic())
                conn = attempt.enter_context(pool.connection(wait))
                attempt.enter_context(conn.transaction())
                if self._enforce_login_role:
                    self._require_safe_login_role(conn)
                conn.execute(query, params)
            except BaseException as exc:
                attempt.__exit__(type(exc), exc, exc.__traceback__)
                if isinstance(exc, psycopg.OperationalError) and conn is not None and conn.broken:
                    continue
                raise
            stack.enter_context(attempt)
            return conn
        raise psycopg.OperationalError("Every pooled database connection was lost.")

    def _require_safe_login_role(self, conn: psycopg.Connection) -> None:
        """Check the login role on the process's first transaction, and fail every transaction while it is unsafe."""
        problems = self._login_role_problems
        if problems is None:
            problems = describe_login_role(conn).problems
            with self._lock:
                first = self._login_role_problems is None
                self._login_role_problems = problems
            if problems and first:
                logger.error("unsafe_database_login_role", extra={"problems": "; ".join(problems)})
        if problems:
            raise UnsafeLoginRoleError

    def setup_statement(
        self, role: str, context: Mapping[str, str], *, read_only: bool = False
    ) -> tuple[sql.Composed, list[str]]:
        """The single statement that applies role, timeouts, and full tenant context.

        ``set_config('role', ...)`` changes the same setting as ``SET LOCAL
        ROLE``, with the same membership check. Every value is a bound parameter.

        The idle-in-transaction limit is part of it only when configured. The
        server ends a session that waits that long for the next statement of
        its transaction, so the limit bounds each idle gap, not the whole
        transaction.

        ``read_only`` adds ``transaction_read_only``, the setting ``SET
        TRANSACTION READ ONLY`` changes (``read_only_transactions``).
        """
        if role not in (API_ROLE, WORKER_ROLE):
            raise ValueError("unknown database role")
        unknown = set(context) - set(CONTEXT_KEYS)
        if unknown:
            raise ValueError(f"unknown context settings: {sorted(unknown)}")
        pairs = [("role", role)]
        if read_only:
            pairs.append(("transaction_read_only", "on"))
        pairs.append(("statement_timeout", str(self._statement_timeout_ms)))
        # pack:app-search:start
        if (asked := _STATEMENT_TIMEOUT_MS.get()) is not None:  # inside ``statement_timeout``: the shorter of the two
            pairs[-1] = ("statement_timeout", str(min(asked, self._statement_timeout_ms)))
        # pack:app-search:end
        if self._idle_in_transaction_timeout_ms > 0:
            # Only when configured: a transaction-local '0' would switch off a timeout that an operator set on the
            # role or the database, while leaving the setting out keeps whatever the server has in force.
            pairs.append(("idle_in_transaction_session_timeout", str(self._idle_in_transaction_timeout_ms)))
        pairs += [(key, context.get(key, "")) for key in CONTEXT_KEYS]
        query = sql.SQL("SELECT ") + sql.SQL(", ").join([_SET_CONFIG] * len(pairs))
        return query, [item for pair in pairs for item in pair]

    @contextmanager
    def keeping_a_worker_connection_free(self, *, slow: bool = False) -> Iterator[None]:
        """For work after a response: however many threads run it, their system transactions together hold at most
        ``DATABASE_WORKER_POOL_MAX_SIZE - 1`` worker connections, so one stays free for readiness and rate limits.
        Those of the threads marked ``slow`` hold at most one fewer still (one, at least), so that database work of
        slow events leaves a connection to the others. With a pool of two there is only the one, and the others wait
        for it. A place goes to the thread that has waited longest (``_Turns``).

        The mark is this thread's. A system transaction past a limit waits for a place, then for its connection in the
        pool, ``PASS_CONNECTION_WAIT_SECONDS`` for both together, then fails (``DependencyUnavailableError``; past a
        limit, after the line ``database_pass_connections_exhausted``). A transaction the thread opens inside a system
        one takes no further place, so that the thread cannot wait for itself: it takes a second connection, which no
        limit counts. A system one inside a tenant transaction does take a place, and may wait the whole time for it
        with that connection held. No transaction inside another waits in the pool longer than the connect timeout.
        """
        outer: bool | None = getattr(self._thread, "slow", None)  # None: not marked
        self._thread.slow = slow
        try:
            yield
        finally:
            self._thread.slow = outer

    @contextmanager
    def _spared_place(self, role: str) -> Iterator[float | None]:
        """On a thread of the pass: a place for a system transaction, and until when (``time.monotonic()``) the
        transaction may wait for its connection. None where the pool's own wait holds: on every other thread, and
        inside another transaction of this one."""
        thread = self._thread
        slow: bool | None = getattr(thread, "slow", None)
        if slow is None:
            yield None
            return
        give_up = time.monotonic() + PASS_CONNECTION_WAIT_SECONDS
        inside: bool = getattr(thread, "inside", False)
        with ExitStack() as held:
            if role == WORKER_ROLE and not getattr(thread, "holds_place", False):
                # A slow thread takes a place of its kind first: waiting for it, it holds nothing the others need.
                limits = [(self._slow_places, self._slow_limit)] if slow else []
                limits.append((self._pass_places, self._pass_limit))
                for places, limit in limits:
                    if not places.acquire(timeout=max(0.0, give_up - time.monotonic())):
                        logger.warning("database_pass_connections_exhausted", extra={"slow": slow, "limit": limit})
                        raise DependencyUnavailableError(DATABASE_UNAVAILABLE)
                    held.callback(places.release)
                thread.holds_place = True
                held.callback(setattr, thread, "holds_place", False)
            thread.inside = True
            held.callback(setattr, thread, "inside", inside)
            yield None if inside else give_up

    @contextmanager
    def transaction(self, role: str, context: Mapping[str, str]) -> Iterator[psycopg.Connection]:
        read_only_work = _READ_ONLY_WORK.get()
        query, params = self.setup_statement(role, context, read_only=read_only_work is not None)
        scope = self._scope.get()
        if scope is not None and role == API_ROLE and not scope.ended:
            # pack:api-keys:start
            if scope.read_only_work is not None:
                # Begun inside ``read_only_transactions`` (a request an API key made): every block of the request is
                # read-only, so a block joins it, and a write is refused as one outside the scope is.
                try:
                    with scope.block(query, params) as conn:
                        yield conn
                except psycopg.errors.ReadOnlySqlTransaction as exc:
                    raise _refused_write(scope.read_only_work) from exc
                return
            # pack:api-keys:end
            if read_only_work is not None:
                # Joined, it would leave the rest of the request's transaction read-only; run apart, it would hold a
                # second request connection. No route runs read-only work in a request transaction: refuse it.
                raise RuntimeError(f"{read_only_work} is read-only, so it cannot join a request transaction.")
            with scope.block(query, params) as conn:
                yield conn
            return
        try:
            with self._spared_place(role) as give_up, ExitStack() as stack:
                conn = self._begin_outside_scope(stack, role, query, params, give_up)
                yield conn
                _require_committable(conn)
        except (PoolTimeout, *_SESSION_LOST) as exc:
            raise DependencyUnavailableError(DATABASE_UNAVAILABLE) from exc
        except psycopg.errors.ReadOnlySqlTransaction as exc:
            if read_only_work is None:  # a server that is itself read-only (a standby): as before, not ours to name
                raise
            raise _refused_write(read_only_work) from exc

    def _begin_outside_scope(
        self, stack: ExitStack, role: str, query: sql.Composed, params: list[str], give_up: float | None
    ) -> psycopg.Connection:
        """``begin``, bounding the request threads that wait for a connection (see the class docstring)."""
        with self._waiter_place(role):
            return self.begin(stack, role, query, params, give_up=give_up)

    @contextmanager
    def _waiter_place(self, role: str) -> Iterator[None]:
        """For a request thread: hold a place of the role's own and one of the shared budget, or fail at once, holding
        neither. A thread of the pass, or one that says it is no request thread, takes none."""
        of_the_pass = getattr(self._thread, "slow", None) is not None
        if of_the_pass or getattr(threading.current_thread(), _NO_REQUEST_THREAD, False):
            yield
            return
        limits = ((self._role_waiters[role], self.role_waiters_limits[role]), (self._waiters, self.waiters_limit))
        with ExitStack() as places:
            for waiters, limit in limits:
                if not waiters.acquire(blocking=False):
                    logger.warning("database_waiters_exhausted", extra={"role": role, "limit": limit})
                    raise DependencyUnavailableError(DATABASE_UNAVAILABLE)
                places.callback(waiters.release)
            yield

    # -- Request scope ----------------------------------------------------------

    def begin_request_scope(
        self,
        on_release: Callable[[], None] | None = None,
        on_reopen: Callable[[], Callable[[], None] | None] | None = None,
    ) -> contextvars.Token[RequestScope | None]:
        """Start a request scope.

        ``on_release`` runs once ``release()`` has committed the scope's
        transaction early. ``on_reopen`` runs before the next block opens a
        new transaction in the scope. It takes the request's place back at
        once and returns ``None``, or returns the wait for one: a call that
        blocks until the request may hold a request connection again. Either
        raises ``DependencyUnavailableError`` when the request may not. The
        scope runs the wait holding a connection waiter's place.
        """
        return self._scope.set(RequestScope(self, on_release, on_reopen))

    @property
    def api_pool_size(self) -> int:
        return self._sizes[API_ROLE]

    @property
    def worker_pool_size(self) -> int:
        return self._sizes[WORKER_ROLE]

    @property
    def connect_timeout(self) -> float:
        """How long a call may wait for a connection (``DATABASE_CONNECT_TIMEOUT_SECONDS``)."""
        return self._connect_timeout

    def end_request_scope(
        self, token: contextvars.Token[RequestScope | None], *, error: BaseException | None
    ) -> Callable[[], None] | None:
        """End the scope in the caller's context; return the blocking commit or rollback to run, if any.

        The context variable must be reset in the context that set it (the
        event loop), while the commit belongs in a worker thread. Returns
        ``None`` when no transaction is open, so no thread hop is needed.

        ``error`` is what the request raised, or ``None`` if it completed:

        - Completed, or a ``DomainError`` that declares a status (a 4xx, or a
          503 the service chose): commit. It is an expected outcome whose
          writes must persist, such as the audit entry of a denied action
          (NT-07).
        - Any other error (a bug, a cancelled request, a bare ``DomainError``,
          which is a 500): roll back, so an unexpected failure never leaves
          committed writes behind it.

        If a block rolled the request transaction back and the handler still
        completed, the work of earlier blocks is gone, so the request fails
        instead of reporting a success that did not happen.
        """
        scope = self._scope.get()
        self._scope.reset(token)
        if scope is None:
            return None
        scope.ended = True  # for a context copied inside the request, which still sees the scope
        if error is None and scope.rolled_back:
            raise RuntimeError(
                "A database block raised and rolled back the request transaction, but the request completed. "
                "Let the error propagate, or use explicit transactions for this route."
            )
        if not scope.is_open:
            return None
        if error is None or (isinstance(error, DomainError) and error.status != 500):
            return scope.commit
        return functools.partial(scope.rollback, error)

    def release_request_transaction(self) -> None:
        scope = self._scope.get()
        if scope is not None and not scope.ended and not scope.released:
            scope.release()

    def in_request_transaction(self) -> bool:
        scope = self._scope.get()
        return scope is not None and not scope.ended and scope.is_open

    def close(self) -> None:
        """Close the pools, the newest first (the reverse of the order they opened in, on first use), each whatever
        closing another raised; then raise the first error, noting any other pool that failed.

        Each failure is logged here, with its pool's role (``database_pool_close_failed``): a caller that logs what this
        raises and goes on (a failed startup's cleanup) sees the first error only."""
        with self._lock:
            pools, self._pools = self._pools, {}
        failures: list[tuple[str, Exception]] = []
        for role, pool in reversed(pools.items()):
            try:
                pool.close()
            except Exception as error:  # noqa: BLE001 - every pool closes; the first error is raised below
                # The type, not the message, which could quote a connection string.
                logger.warning("database_pool_close_failed", extra={"role": role, "error_type": type(error).__name__})
                failures.append((role, error))
        if failures:
            (_, first), *after = failures
            for role, later in after:
                first.add_note(f"Closing the {role} pool failed too ({type(later).__name__}).")
            raise first


class RequestScope:
    """One lazily opened ``app_api`` transaction shared by a request's blocks.

    ``release()`` commits it early, before a slow external call, and hands
    the request's admission place back (``on_release``). The scope goes on:
    the next block waits for a place again (``on_reopen``) and opens a new
    transaction, which the end of the request commits or rolls back like the
    first. So only what the request wrote before a release is committed by
    it; what it writes after commits or rolls back with the request.

    Once the request has ended (``ended``), the database no longer lets a
    block join the scope: a block that still sees it, in a context copied
    inside the request, runs on its own, holding no admission place.
    """

    def __init__(
        self,
        db: Database,
        on_release: Callable[[], None] | None = None,
        on_reopen: Callable[[], Callable[[], None] | None] | None = None,
    ) -> None:
        self._db = db
        self._on_release = on_release
        self._on_reopen = on_reopen
        self._stack: ExitStack | None = None
        self._conn: psycopg.Connection | None = None
        self._applied: list[str] | None = None
        self._depth = 0
        self.rolled_back = False
        self.released = False  # committed early, and the place handed back: the next block reopens
        self.ended = False  # the request has ended (``Database.end_request_scope``)
        # pack:api-keys:start
        # The work ``read_only_transactions`` named when the request began, or None.
        self.read_only_work = _READ_ONLY_WORK.get()
        # pack:api-keys:end

    @property
    def is_open(self) -> bool:
        return self._conn is not None

    @contextmanager
    def block(self, query: sql.Composed, params: list[str]) -> Iterator[psycopg.Connection]:
        if self._depth:
            # A nested block would switch the shared transaction's context
            # under the outer block, and its rollback would release the
            # connection the outer block still uses.
            raise RuntimeError("Nested database blocks are not supported inside a request transaction.")
        if self.rolled_back:
            # The earlier blocks' work is gone; continuing would commit only part of the request.
            raise RuntimeError("The request transaction was rolled back by an earlier error.")
        self._depth += 1
        try:
            yield from self._block(query, params)
        finally:
            self._depth -= 1

    def _block(self, query: sql.Composed, params: list[str]) -> Iterator[psycopg.Connection]:
        try:
            if self._conn is None:
                conn = self._open(query, params)
            else:
                conn = self._conn
                if params != self._applied:
                    conn.execute(query, params)
                    self._applied = params
        except BaseException as exc:
            # Whatever failed, the shared transaction must not stay open in an unknown state.
            self._rollback(exc)
            if isinstance(exc, (PoolTimeout, *_SESSION_LOST)):
                raise DependencyUnavailableError(DATABASE_UNAVAILABLE) from exc
            raise
        try:
            yield conn
            _require_committable(conn)
        except BaseException as exc:
            self._rollback(exc)
            if isinstance(exc, _SESSION_LOST):
                raise DependencyUnavailableError(DATABASE_UNAVAILABLE) from exc
            raise

    def _open(self, query: sql.Composed, params: list[str]) -> psycopg.Connection:
        if self.released:
            self._reopen()
        stack = ExitStack()
        try:
            conn = self._db.begin(stack, API_ROLE, query, params)
        except BaseException:
            stack.close()
            raise
        self._stack, self._conn, self._applied = stack, conn, params
        return conn

    def _reopen(self) -> None:
        """Before the first block after ``release()``: take the request's place back, waiting for one if need be.

        A thread that has to wait holds a connection waiter's place meanwhile
        (see ``Database``), and fails at once with a 503 when none is free.
        A failed wait opens nothing, so nothing is lost, and the request's
        next block tries again.
        """
        wait = self._on_reopen() if self._on_reopen is not None else None
        if wait is not None:
            with self._db._waiter_place(API_ROLE):
                wait()
        self.released = False

    def commit(self) -> None:
        if self._conn is None:
            return
        try:
            _require_committable(self._conn)
        except BaseException as exc:
            self._rollback(exc)
            if isinstance(exc, _SESSION_LOST):
                raise DependencyUnavailableError(DATABASE_UNAVAILABLE) from exc
            raise
        stack, self._stack, self._conn, self._applied = self._stack, None, None, None
        if stack is not None:
            try:
                stack.close()  # exits the transaction (COMMIT), then returns the connection
            except _SESSION_LOST as exc:
                raise DependencyUnavailableError(DATABASE_UNAVAILABLE) from exc

    def rollback(self, error: BaseException) -> None:
        """Roll back and end the scope, because the request failed with ``error``."""
        self._rollback(error)

    def release(self) -> None:
        """Commit now and hand the place back, before a slow external call; the next block reopens."""
        if self._depth:
            # The block still uses the connection that a commit would return to the pool.
            raise RuntimeError("release() cannot be called inside a database block.")
        if self.rolled_back:
            raise RuntimeError("The request transaction was rolled back by an earlier error.")
        # pack:import-export:start
        if _KEPT.get():
            raise RuntimeError("release() would commit part of what must be committed as one.")
        # pack:import-export:end
        try:
            self.commit()
        finally:
            self.released = True
            if self._on_release is not None:
                self._on_release()

    def _rollback(self, exc: BaseException) -> None:
        stack, self._stack, self._conn, self._applied = self._stack, None, None, None
        if stack is not None:
            self.rolled_back = True
            try:
                stack.__exit__(type(exc), exc, exc.__traceback__)
            except _SESSION_LOST as rollback_error:
                # The ROLLBACK itself failed, so the connection is closed and the
                # server discards the transaction. Report the outage, as an
                # unscoped transaction does.
                raise DependencyUnavailableError(DATABASE_UNAVAILABLE) from rollback_error


def _require_committable(conn: psycopg.Connection) -> None:
    """Refuse to end a block as a success when its transaction can no longer commit.

    - A statement failed and its error was caught: PostgreSQL would turn
      ``COMMIT`` into ``ROLLBACK`` silently.
    - The connection was lost (the server ended the session, a pooler
      restarted, a deadline closed it) and the error was caught: psycopg
      would leave the block without a ``COMMIT`` and without an error.
      This raises ``OperationalError``, so callers report a 503.
    """
    status = conn.info.transaction_status
    if status == TransactionStatus.INTRANS:
        return
    if status == TransactionStatus.INERROR:
        raise RuntimeError("A statement failed inside this transaction, so it cannot commit.")
    if conn.closed or status == TransactionStatus.UNKNOWN:
        raise psycopg.OperationalError("The database connection was lost inside this transaction; nothing committed.")
    raise RuntimeError("The transaction ended inside the block, so its work cannot be committed here.")


# ---------------------------------------------------------------------------
# Generic transactions for modules
# ---------------------------------------------------------------------------


class PgTx[R]:
    """``Tx`` implementation: a module repository plus kernel facilities on one connection."""

    def __init__(
        self,
        conn: psycopg.Connection,
        repo: R,
        on_record: Callable[[UUID, str], None] | None,
        clock: Clock | None,
        actor_external_id: str | None = None,
    ) -> None:
        self._conn = conn
        self._repo = repo
        self._on_record = on_record
        self._clock = clock
        self._actor_external_id = actor_external_id

    @property
    def repo(self) -> R:
        return self._repo

    def record(self, event: DomainEvent) -> None:
        # The application clock (not the database's) schedules outbox work, so
        # occurrence, availability, leases, and backoff all use one timeline.
        now = self._clock.now() if self._clock is not None else None
        event_id = insert_outbox_event(self._conn, event, now)
        if self._on_record is not None:
            self._on_record(event_id, event.event_type)

    def audit(self, entry: AuditEntry) -> None:
        insert_audit_entry(self._conn, entry, self._actor_external_id)

    def lock_my_role(self, org_id: UUID) -> Role | None:
        return lock_my_membership(self._conn, org_id)


class PgTransactions[R]:
    """``Transactions[R]`` for one module: builds its repository on each transaction."""

    def __init__(
        self,
        db: Database,
        factory: Callable[[psycopg.Connection], R],
        on_record: Callable[[UUID, str], None] | None = None,
        clock: Clock | None = None,
    ) -> None:
        self._db = db
        self._factory = factory
        self._on_record = on_record
        self._clock = clock

    @contextmanager
    def as_identity(self, external_user_id: str) -> Iterator[PgTx[R]]:
        with self._db.transaction(API_ROLE, {"app.clerk_user_id": external_user_id}) as conn:
            yield PgTx(conn, self._factory(conn), self._on_record, self._clock)

    @contextmanager
    def as_tenant(self, ctx: TenantContext) -> Iterator[PgTx[R]]:
        context = {
            "app.clerk_user_id": ctx.external_user_id,
            "app.user_id": str(ctx.user_id),
            "app.org_id": str(ctx.org_id) if ctx.org_id else "",
        }
        with self._db.transaction(API_ROLE, context) as conn:
            yield PgTx(conn, self._factory(conn), self._on_record, self._clock, ctx.actor_external_id)

    @contextmanager
    def as_system(self) -> Iterator[PgTx[R]]:
        with self._db.transaction(WORKER_ROLE, {}) as conn:
            yield PgTx(conn, self._factory(conn), self._on_record, self._clock)

    def release(self) -> None:
        self._db.release_request_transaction()
