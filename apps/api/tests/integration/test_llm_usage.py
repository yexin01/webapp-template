"""The tokens of a day in the database (LLM-15): what each call adds, who may read it, what happens to it when a user
or an organization is removed, the route, the budgets of the settings, and the job that prunes."""

from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from datetime import timedelta
from typing import Any
from uuid import UUID

import psycopg
import pytest
from anyio.from_thread import start_blocking_portal

from app.kernel.errors import BudgetExceededError, RateLimitedError
from app.kernel.http.own_threads import OwnThreads
from app.kernel.infrastructure.db import Database, ReadOnlyTransactionError, read_only_transactions
from app.kernel.tenancy import Role
from app.modules.identity.domain import ExternalMembership
from app.modules.llm.adapters import MockEmbeddingModel
from app.modules.llm.api import Caller, ChatRequest, Message, Usage
from app.modules.llm.domain import EmbeddingPurpose, Embeddings
from tests.conftest import Harness, require_superuser, superuser_query
from tests.llm_fakes import ScriptedChatModel, says
from tests.waiter_places import Crowd

pytestmark = pytest.mark.db

CRON_SECRET = "cron-secret-test_only-usage-0123456789abcd"  # test-only value
USAGE = "/api/v1/llm/usage"
TODAY = "2026-06-01"  # the harness clock starts here, at noon UTC
HELLO = ChatRequest((Message.user("Hello"),))


def caller(h: Harness, user: str, feature: str = "notes", org: str | None = None) -> Caller:
    return Caller.of(h.context(user, org), feature)


def rows(h: Harness, sql: str = "") -> list[tuple[Any, ...]]:
    return superuser_query(
        h.database_url,
        f"""
        SELECT u.clerk_user_id, o.clerk_org_id, l.day::text, l.feature, l.provider, l.model, l.requests,
               l.input_tokens, l.cached_input_tokens, l.output_tokens
        FROM app.llm_usage l JOIN app.users u ON u.id = l.user_id
        LEFT JOIN app.organizations o ON o.id = l.org_id {sql}
        ORDER BY 1, 2 NULLS FIRST, 3, 4, 5, 6
        """,
    )


def everyone(h: Harness, day: str = TODAY) -> int:
    found = superuser_query(h.database_url, "SELECT tokens FROM app.llm_usage_days WHERE day = %s", (day,))
    return int(found[0][0]) if found else 0


def scripted(make_harness: Callable[..., Harness], *steps: Any, **settings: Any) -> Harness:
    h = make_harness(settings or None, chat_model=ScriptedChatModel(*steps))
    h.directory.set("user_a", [ExternalMembership("org_a", Role.MEMBER)])
    return h


def test_a_call_is_added_to_the_row_of_its_day_user_organization_feature_and_model(
    make_harness: Callable[..., Harness],
) -> None:
    answer = says("Hi.", usage=Usage(100, 7, 40))
    h = scripted(make_harness, *[answer] * 4)
    model = h.container.llm.language_model
    for who in (
        caller(h, "user_a"),
        caller(h, "user_a"),
        caller(h, "user_a", "search"),
        caller(h, "user_a", "notes", "org_a"),
    ):
        model.generate(who, HELLO)
    assert rows(h) == [
        ("user_a", None, TODAY, "notes", "scripted", "scripted-model", 2, 200, 80, 14),
        ("user_a", None, TODAY, "search", "scripted", "scripted-model", 1, 100, 40, 7),
        ("user_a", "org_a", TODAY, "notes", "scripted", "scripted-model", 1, 100, 40, 7),
    ]
    assert everyone(h) == 4 * 107


def test_the_mock_embeddings_are_counted_too(make_harness: Callable[..., Harness]) -> None:
    h = make_harness()
    h.container.llm.embeddings.embed_documents(caller(h, "user_a", "library"), ["one two", "three"])
    assert [row[3:] for row in rows(h)] == [("library", "mock", "mock-embedding", 1, 2, 0, 0)]


def test_the_applications_own_work_is_on_the_days_total_and_on_no_persons_row(
    make_harness: Callable[..., Harness],
) -> None:
    h = make_harness()
    h.container.llm.embeddings.embed_documents(Caller(None, None, "library"), ["one two", "three"])
    assert rows(h) == []
    assert everyone(h) == 2


def test_calls_that_finish_at_once_add_up(make_harness: Callable[..., Harness]) -> None:
    h = make_harness()
    who, embeddings = caller(h, "user_a"), h.container.llm.embeddings
    start = threading.Barrier(6)

    def embed() -> None:
        start.wait()
        for _ in range(5):
            embeddings.embed_query(who, "one word")

    threads = [threading.Thread(target=embed) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    [row] = rows(h)
    assert (row[6], row[7]) == (30, 60)
    assert everyone(h) == 60


class Asked(MockEmbeddingModel):
    """The mock, keeping what it was asked to embed."""

    def __init__(self) -> None:
        super().__init__()
        self.batches: list[Sequence[str]] = []

    def embed(self, texts: Sequence[str], purpose: EmbeddingPurpose) -> Embeddings:
        self.batches.append(texts)
        return super().embed(texts, purpose)


def test_a_call_that_could_not_be_counted_is_not_made(make_harness: Callable[..., Harness]) -> None:
    """Some work runs with read-only transactions (``read_only_transactions``). The count of a call made there could
    never be written, so the provider is not asked at all: the budget is not passed by what nobody counts."""
    model = Asked()
    h = make_harness(embedding_model=model)
    who = caller(h, "user_a", "search")
    with read_only_transactions("a task that only reads"), pytest.raises(ReadOnlyTransactionError):
        h.container.llm.embeddings.embed_query(who, "a question")
    assert model.batches == []
    assert rows(h) == []


def test_generations_and_embeddings_take_their_places_from_one_set(make_harness: Callable[..., Harness]) -> None:
    h = make_harness({"llm_max_concurrent_calls": 1})
    who = caller(h, "user_a")
    stream = h.container.llm.language_model.stream(who, HELLO)
    with pytest.raises(RateLimitedError):
        h.container.llm.embeddings.embed_query(who, "a")
    stream.close()
    h.container.llm.embeddings.embed_query(who, "a")


def test_a_count_stays_when_the_work_around_the_call_fails(make_harness: Callable[..., Harness]) -> None:
    """As an outbox handler makes it: inside a transaction of its own that then rolls back."""
    h = scripted(make_harness, says("Hi."))
    who = caller(h, "user_a")

    def handler() -> None:
        with h.container.kernel.store.as_system():
            h.container.llm.language_model.generate(who, HELLO)
            raise RuntimeError("the handler failed")

    with pytest.raises(RuntimeError):
        handler()
    assert len(rows(h)) == 1


def test_a_call_on_a_thread_of_its_own_is_counted_while_requests_take_every_waiter_place(
    make_harness: Callable[..., Harness],
) -> None:
    """The crowd gathers while the model answers, so that the count is what meets it. It waits for its connection:
    losing it would leave the tokens out of the budgets."""
    crowds: list[Crowd] = []
    gathered = threading.Event()

    def answer_in_a_crowd(request: ChatRequest) -> Any:
        crowds.append(Crowd(h.container.kernel.database))
        crowds[0].gather()
        gathered.set()
        return says("Hi.", usage=Usage(100, 7))

    h = scripted(make_harness, answer_in_a_crowd)
    who = caller(h, "user_a")
    with start_blocking_portal() as portal:
        call = portal.start_task_soon(OwnThreads(1).run, lambda: h.container.llm.language_model.generate(who, HELLO))
        try:
            assert gathered.wait(60), "the crowd did not gather"  # a busy machine takes long
            with pytest.raises(TimeoutError):
                call.result(2)  # the count waits
        finally:
            for crowd in crowds:
                crowd.disperse()
        assert call.result(10).text == "Hi."
    assert [row[6:] for row in rows(h)] == [(1, 100, 0, 7)]


def test_a_user_deleted_during_a_call(make_harness: Callable[..., Harness]) -> None:
    h = scripted(make_harness, lambda _: (delete_user(h, "user_a"), says("Hi."))[1])
    who = caller(h, "user_a")
    assert h.container.llm.language_model.generate(who, HELLO).text == "Hi."
    assert rows(h) == []
    assert everyone(h) == 15


def delete_user(h: Harness, user: str) -> None:
    require_superuser(h.database_url)
    superuser_query(h.database_url, "DELETE FROM app.users WHERE clerk_user_id = %s", (user,))


def test_an_organization_removed_keeps_the_users_count_and_a_user_takes_theirs_with_them(
    make_harness: Callable[..., Harness],
) -> None:
    answer = says("Hi.", usage=Usage(10, 1))
    h = scripted(make_harness, answer, answer, answer)
    model = h.container.llm.language_model
    model.generate(caller(h, "user_a"), HELLO)
    model.generate(caller(h, "user_a", org="org_a"), HELLO)
    require_superuser(h.database_url)
    # The same day, feature and model, in and out of the organization: clearing it must not collide the two rows.
    superuser_query(h.database_url, "DELETE FROM app.organizations WHERE clerk_org_id = 'org_a'")
    assert [(row[1], row[6], row[7]) for row in rows(h)] == [(None, 1, 10), (None, 1, 10)]
    model.generate(caller(h, "user_a"), HELLO)  # adds to the personal row, not to the one that lost its organization
    assert sorted((row[6], row[7]) for row in rows(h)) == [(1, 10), (2, 20)]
    assert h.container.llm.usage.today(h.context("user_a")).used == 33
    delete_user(h, "user_a")
    assert superuser_query(h.database_url, "SELECT count(*) FROM app.llm_usage") == [(0,)]
    assert everyone(h) == 33


class TestTheRoute:
    def test_a_user_reads_their_own_tokens_of_the_day(self, make_harness: Callable[..., Harness]) -> None:
        h = scripted(make_harness, *[says("Hi.", usage=Usage(100, 7))] * 3, llm_tokens_per_user_per_day=1000)
        model = h.container.llm.language_model
        model.generate(caller(h, "user_a", "search"), HELLO)
        model.generate(caller(h, "user_a", "notes", "org_a"), HELLO)
        model.generate(caller(h, "user_b", "notes"), HELLO)

        read = h.client.get(USAGE, headers=h.login("user_a"))
        assert read.status_code == 200, read.text
        assert read.json() == {
            "day": TODAY,
            "used": 214,  # theirs, in every workspace; nobody else's
            "limit": 1000,
            "resets_at": "2026-06-02T00:00:00Z",
            "features": [{"feature": "notes", "used": 107}, {"feature": "search", "used": 107}],
        }
        h.clock.advance(days=1)
        later = h.client.get(USAGE, headers=h.login("user_a")).json()
        assert (later["day"], later["used"], later["features"]) == ("2026-06-02", 0, [])

    def test_it_needs_a_session(self, make_harness: Callable[..., Harness]) -> None:
        assert make_harness().client.get(USAGE).status_code == 401

    def test_it_answers_while_no_provider_is_configured(self, make_harness: Callable[..., Harness]) -> None:
        h = make_harness({"llm_mode": "disabled"})
        assert h.client.get(USAGE, headers=h.login("user_a")).json()["used"] == 0

    def test_a_session_someone_else_started_reads_nothing(self, make_harness: Callable[..., Harness]) -> None:
        h = make_harness()
        refused = h.client.get(USAGE, headers=h.login("user_a", actor="user_staff"))
        assert (refused.status_code, refused.json()["code"]) == (403, "FORBIDDEN")

    def test_a_database_that_does_not_answer_is_a_503(self, make_harness: Callable[..., Harness]) -> None:
        down = Database(
            "postgresql://u:p@127.0.0.1:1/app",  # nothing listens here
            api_pool_size=1,
            worker_pool_size=1,
            connect_timeout=0.2,
            statement_timeout_ms=1000,
            request_threads=40,
        )
        h = make_harness(database=down)
        refused = h.client.get(USAGE, headers=h.login("user_a"))
        assert (refused.status_code, refused.json()["code"]) == (503, "DEPENDENCY_UNAVAILABLE")


def test_the_budgets_of_the_settings_stop_the_next_call(make_harness: Callable[..., Harness]) -> None:
    h = scripted(
        make_harness, says("Hi.", usage=Usage(10, 1)), says("Hi.", usage=Usage(10, 1)),
        llm_tokens_per_user_per_day=1000, llm_tokens_global_per_day=13,
    )  # fmt: skip
    h.container.llm.embeddings.embed_query(caller(h, "user_a"), "two words")  # 2 of everyone's 13
    model = h.container.llm.language_model
    model.generate(caller(h, "user_a"), HELLO)  # 13: everyone's day is used up
    with pytest.raises(BudgetExceededError):
        model.generate(caller(h, "user_b"), HELLO)
    with pytest.raises(BudgetExceededError):
        h.container.llm.embeddings.embed_query(caller(h, "user_b"), "word")
    h.clock.advance(days=1)
    model.generate(caller(h, "user_b"), HELLO)


class TestWhoReadsWhat:
    def counts_of(self, h: Harness, user_id: UUID, table: str = "llm_usage") -> list[tuple[Any, ...]]:
        """What the request role sees of ``table`` while it acts for ``user_id``."""
        with psycopg.connect(h.database_url) as conn:
            conn.execute(
                "SELECT set_config('role', 'app_api', true), set_config('app.user_id', %s, true)", (str(user_id),)
            )
            return conn.execute(f"SELECT * FROM app.{table}").fetchall()  # type: ignore[arg-type]

    def test_a_request_sees_its_users_rows_only_and_never_everyones_total(
        self, make_harness: Callable[..., Harness]
    ) -> None:
        h = scripted(make_harness, says("Hi."), says("Hi."))
        a, b = caller(h, "user_a"), caller(h, "user_b")
        h.container.llm.language_model.generate(a, HELLO)
        h.container.llm.language_model.generate(b, HELLO)
        assert len(self.counts_of(h, a.user_id)) == 1
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            self.counts_of(h, a.user_id, "llm_usage_days")

    def test_a_request_writes_neither_table(self, make_harness: Callable[..., Harness]) -> None:
        h = scripted(make_harness, says("Hi."))
        who = caller(h, "user_a")
        h.container.llm.language_model.generate(who, HELLO)
        for statement in (
            "UPDATE app.llm_usage SET input_tokens = 0",
            "DELETE FROM app.llm_usage",
            "INSERT INTO app.llm_usage_days (day, tokens) VALUES ('2026-06-01', 0)",
        ):
            with psycopg.connect(h.database_url) as conn:
                conn.execute(
                    "SELECT set_config('role', 'app_api', true), set_config('app.user_id', %s, true)",
                    (str(who.user_id),),
                )
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    conn.execute(statement)  # type: ignore[arg-type]


def test_the_job_deletes_the_counts_of_days_older_than_400(make_harness: Callable[..., Harness]) -> None:
    h = make_harness({"cron_secret": CRON_SECRET})
    who = caller(h, "user_a")
    today = h.clock.now().date()
    for days_ago in (401, 400, 399, 0):
        day = today - timedelta(days=days_ago)
        superuser_query(
            h.database_url,
            """INSERT INTO app.llm_usage (day, user_id, feature, provider, model, requests, input_tokens,
                   cached_input_tokens, output_tokens) VALUES (%s, %s, 'f', 'p', 'm', 1, 1, 0, 0)""",
            (day, who.user_id),
        )
        superuser_query(h.database_url, "INSERT INTO app.llm_usage_days (day, tokens) VALUES (%s, 1)", (day,))

    ran = h.client.get("/api/v1/jobs/prune-llm-usage", headers={"Authorization": f"Bearer {CRON_SECRET}"})
    assert ran.status_code == 200, ran.text
    assert ran.json()["summary"] == {"llm_usage_rows": 2}
    kept = [today - timedelta(days=n) for n in (400, 399, 0)]
    for table in ("llm_usage", "llm_usage_days"):
        found = superuser_query(h.database_url, f"SELECT day FROM app.{table} ORDER BY day")
        assert [day for (day,) in found] == kept, table
