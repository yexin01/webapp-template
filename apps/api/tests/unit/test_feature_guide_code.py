"""The Python a feature guide shows is run as it stands: a name, an argument or a method that the code does not have
fails here, and so does a bound that is shown and not applied.

A block is fenced ```` ```python <label> ````. Only this repository runs them, as it runs the lists of
``test_feature_guides.py``."""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace  # pack:first-steps
from datetime import date
from pathlib import Path
from types import SimpleNamespace  # pack:first-steps
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.kernel import tenancy  # pack:first-steps
from app.kernel.errors import BudgetExceededError, NotFoundError, RateLimitedError
from app.kernel.first_steps import FirstSteps  # pack:first-steps
from app.kernel.ports import AuditEntry
from app.kernel.tenancy import ContextKind, TenantContext
from app.modules.first_steps.service import FirstStepsService  # pack:first-steps
from app.modules.llm.api import Caller, ChatRequest, ContextTooLongError, Message
from app.modules.llm.domain import LLMCheckResult
from app.modules.llm.ports import LLMProvider
from app.modules.llm.service.check import LLMService
from tests.frozen_clock import FrozenClock
from tests.llm_stubs import KEY, MODEL, Answer, AnthropicDialect, Reply, provider_stub

DOCS = Path(__file__).resolve().parents[4] / "docs" / "features"


def shown(document: str, label: str) -> dict[str, Any]:
    """What the one block ```` ```python <label> ```` of the guide defines, run as it stands."""
    found = re.findall(rf"^```python {label}\n(.*?)^```$", (DOCS / document).read_text(), re.M | re.S)
    assert len(found) == 1, f"{document} has {len(found)} blocks ```python {label}"
    namespace: dict[str, Any] = {"__name__": f"{label}_of_the_guide"}
    exec(compile(found[0], f"docs/features/{document}", "exec"), namespace)  # noqa: S102 - our own document
    return namespace


# --------------------------------------------------------------------------------------------- llm.md, the wiring


class _Counts:
    """What ``PgUsageRepository`` is asked, kept in memory. ``used`` is the caller's tokens of today and everyone's."""

    def __init__(self) -> None:
        self.added: list[tuple[str, str]] = []
        self.used = (0, 0)

    def add(self, day: date, caller: Caller, provider: str, model: str, usage: object) -> None:
        self.added.append((provider, model))

    def tokens(self, day: date, user_id: uuid.UUID) -> tuple[int, int]:
        return self.used

    def prune(self, before: date, limit: int) -> int:
        return 0


class _Transactions:
    def __init__(self, repo: _Counts) -> None:
        self.repo = repo

    @contextmanager
    def as_system(self) -> Iterator[_Transactions]:
        yield self


class _Limiter:
    def __init__(self) -> None:
        self.hits: list[tuple[str, int, int]] = []
        self.full = False

    def hit(self, bucket: str, limit: int, window_seconds: int) -> None:
        self.hits.append((bucket, limit, window_seconds))
        if self.full:
            raise RateLimitedError(retry_after_seconds=1)


def _asking(characters: int) -> ChatRequest:
    return ChatRequest((Message.user("x" * characters),))


class _Audits:
    """What the check of a provider asks, as the guide says it: ``as_tenant`` with ``audit``, and ``capture``."""

    def __init__(self) -> None:
        self.audited: list[str] = []
        self.captured: list[str] = []

    @contextmanager
    def as_tenant(self, ctx: TenantContext) -> Iterator[_Audits]:
        yield self

    def audit(self, entry: AuditEntry) -> None:
        self.audited.append(entry.outcome)

    def capture(self, user_id: uuid.UUID, event: str, properties: object) -> None:
        self.captured.append(event)


def _checked(provider: LLMProvider, limiter: _Limiter) -> LLMCheckResult:
    """An operator's check of ``provider``, wired as the row of ``routes.py`` says."""
    asked = _Audits()
    service = LLMService(
        provider, limiter, asked, transactions=asked, checks_per_user_per_minute=5, checks_global_per_day=100
    )
    ctx = TenantContext(user_id=uuid.uuid4(), external_user_id="operator", kind=ContextKind.PERSONAL)
    result = service.check_as_operator(ctx, None)
    assert (asked.audited, asked.captured) == (["succeeded"], ["llm_check_run"])
    return result


def _clients_opened(monkeypatch: pytest.MonkeyPatch) -> list[httpx.Client]:
    """Every HTTP client built from here on."""
    opened: list[httpx.Client] = []

    class Recorded(httpx.Client):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            opened.append(self)

    monkeypatch.setattr(httpx, "Client", Recorded)
    return opened


def test_the_wiring_that_llm_md_shows_bounds_what_a_call_costs(monkeypatch: pytest.MonkeyPatch) -> None:
    opened = _clients_opened(monkeypatch)
    build = shown("llm.md", "wiring")["build_llm"]
    counts, limiter, dialect = _Counts(), _Limiter(), AnthropicDialect()
    caller = Caller(uuid.uuid4(), None, "test")
    vectors = Reply(body={"data": [{"index": 0, "embedding": [1.0]}], "usage": {"prompt_tokens": 7}})
    answered = dialect.reply(Answer("Hello"), stream=False)
    streamed = dialect.reply(Answer("Hello"), stream=True)

    with provider_stub(answered, streamed) as chat, provider_stub(vectors) as embedded:
        language_model, embeddings, meter, provider, close = build(
            _Transactions(counts),
            FrozenClock(),
            limiter,
            api_key=KEY,
            model=MODEL,
            embedding_key="another-key",
            embedding_model=MODEL,
            base_url=chat.url,
            embedding_base_url=embedded.url,
        )

        assert language_model.generate(caller, _asking(10)).text == "Hello"
        assert chat.requests[0].json()["max_tokens"] == 8192
        assert limiter.hits == [(f"llm:calls:{caller.user_id}", 60, 60)]
        assert len(embeddings.embed_documents(caller, ["a"])) == 1
        assert embedded.requests[0].headers["authorization"] == "Bearer another-key"
        assert [model for _, model in counts.added] == [MODEL, MODEL]

        # What is too long never leaves.
        with pytest.raises(ContextTooLongError):
            language_model.generate(caller, _asking(400_001))
        with pytest.raises(ContextTooLongError):
            embeddings.embed_documents(caller, ["x" * 400_001])

        # Neither does a call past a person's day, everybody's day, or the calls of a minute.
        for used in ((500_000, 0), (0, 5_000_000)):
            counts.used = used
            with pytest.raises(BudgetExceededError):
                language_model.generate(caller, _asking(10))
            with pytest.raises(BudgetExceededError):
                embeddings.embed_documents(caller, ["a"])
        counts.used = (499_999, 4_999_999)
        limiter.full = True
        with pytest.raises(RateLimitedError):
            language_model.generate(caller, _asking(10))
        limiter.full = False
        assert (len(chat.requests), len(embedded.requests)) == (1, 1)

        # Eight calls in flight, answers and batches of embeddings together.
        counts.used = (0, 0)
        open_streams = [language_model.stream(caller, _asking(10)) for _ in range(8)]
        with pytest.raises(RateLimitedError):
            language_model.generate(caller, _asking(10))
        with pytest.raises(RateLimitedError):
            embeddings.embed_documents(caller, ["a"])
        for stream in open_streams:
            stream.close()
        assert len(embeddings.embed_documents(caller, ["a"])) == 1

        assert meter.prune(60) == 0  # once a day
        assert _checked(provider, limiter).ok
        assert (chat.requests[-1].method, chat.requests[-1].headers["x-api-key"]) == ("GET", KEY)
        close()
        assert len(opened) == 2
        assert all(client.is_closed for client in opened)


def test_the_wiring_of_llm_md_runs_without_a_key_from_start_to_close(monkeypatch: pytest.MonkeyPatch) -> None:
    opened = _clients_opened(monkeypatch)
    build = shown("llm.md", "wiring")["build_llm"]
    counts, limiter = _Counts(), _Limiter()
    caller = Caller(uuid.uuid4(), None, "test")

    language_model, embeddings, meter, provider, close = build(_Transactions(counts), FrozenClock(), limiter, mock=True)

    assert "mock model" in language_model.generate(caller, _asking(10)).text
    assert len(embeddings.embed_documents(caller, ["a"])) == 1
    assert [model for _, model in counts.added] == ["mock-model", "mock-embedding"]
    assert _checked(provider, limiter).provider == "mock"
    assert meter.prune(60) == 0
    close()
    assert opened == []


@pytest.mark.parametrize(
    "forgotten", [("api_key",), ("model",), ("embedding_key",), ("embedding_model",), ("api_key", "embedding_model")]
)
def test_the_wiring_of_llm_md_refuses_to_start_without_what_a_real_call_needs(
    monkeypatch: pytest.MonkeyPatch, forgotten: tuple[str, ...]
) -> None:
    opened = _clients_opened(monkeypatch)
    build = shown("llm.md", "wiring")["build_llm"]
    given = {"api_key": KEY, "model": MODEL, "embedding_key": "another-key", "embedding_model": MODEL}
    for argument in forgotten:
        del given[argument]

    with pytest.raises(ValueError, match=f"^missing: {', '.join(forgotten)}$"):
        build(_Transactions(_Counts()), FrozenClock(), _Limiter(), **given)

    assert opened == []


# --------------------------------------------------------------------------------------- README.md, the error handlers


class _Body(BaseModel):
    count: int


def test_the_handlers_that_the_index_shows_answer_refusals_and_repeat_nothing_sent() -> None:
    answer_errors = shown("README.md", "errors")["answer_errors"]
    app = FastAPI()
    answer_errors(app)

    @app.get("/missing")
    def missing() -> None:
        raise NotFoundError()

    @app.get("/busy")
    def busy() -> None:
        raise RateLimitedError(retry_after_seconds=7)

    @app.post("/body")
    def body(sent: _Body) -> None:
        return None

    client = TestClient(app)
    refused = client.get("/missing")
    assert (refused.status_code, refused.json()) == (
        404,
        {"code": "NOT_FOUND", "detail": "The requested resource was not found."},
    )
    assert "retry-after" not in refused.headers
    waiting = client.get("/busy")
    assert (waiting.status_code, waiting.json()["code"], waiting.headers["retry-after"]) == (429, "RATE_LIMITED", "7")
    invalid = client.post("/body", json={"count": "a secret that was typed"})
    assert invalid.status_code == 422
    assert invalid.json() == {
        "code": "VALIDATION_FAILED",
        "errors": [
            {
                "loc": ["body", "count"],
                "msg": "Input should be a valid integer, unable to parse string as an integer",
                "type": "int_parsing",
            }
        ],
    }
    assert "secret" not in invalid.text


# pack:first-steps:start
# ------------------------------------------------------------------------------------ first-steps.md, a module's steps


class _Dismissals:
    def is_dismissed(self, ctx: TenantContext) -> bool:
        return False


class _ListTransactions:
    @contextmanager
    def as_tenant(self, ctx: TenantContext) -> Iterator[SimpleNamespace]:
        yield SimpleNamespace(repo=_Dismissals())


class _Tasks:
    """What the guide's steps ask a module's service: its list, its categories and its preferences."""

    def __init__(self) -> None:
        self.rows: list[str] = []
        self.named: list[str] = []
        self.time_zone: str | None = None
        self.read: list[tuple[str, TenantContext]] = []

    def list(self, ctx: TenantContext, limit: int, after: None) -> list[str]:
        self.read.append(("list", ctx))
        return self.rows[:limit]

    def categories(self, ctx: TenantContext) -> list[str]:
        self.read.append(("categories", ctx))
        return self.named

    def preferences(self, ctx: TenantContext) -> SimpleNamespace:
        self.read.append(("preferences", ctx))
        return SimpleNamespace(time_zone=self.time_zone)


def test_the_steps_that_first_steps_md_gives_a_module_are_listed_and_done_as_it_says() -> None:
    tasks = _Tasks()
    steps = FirstSteps()
    steps.register(
        "tasks",
        [
            shown("first-steps.md", "task_step")["first_step"](tasks),
            shown("first-steps.md", "admin_step")["categories_step"](tasks),
            shown("first-steps.md", "setting_step")["time_zone_step"](tasks),
            shown("first-steps.md", "setting_step")["habit_step"](tasks),
        ],
    )
    service = FirstStepsService(_ListTransactions(), steps)
    personal = TenantContext(uuid.uuid4(), "user_a", ContextKind.PERSONAL)
    member = TenantContext(uuid.uuid4(), "user_b", ContextKind.ORGANIZATION, uuid.uuid4(), "org_a", tenancy.Role.MEMBER)
    admin = replace(member, role=tenancy.Role.ADMIN)

    def told(ctx: TenantContext) -> dict[str, bool]:
        return {step.key: step.done for step in service.list(ctx).steps}

    assert told(member) == {"tasks.create": False, "tasks.time_zone": False, "tasks.habit": False}
    assert ("categories", member) not in tasks.read  # nothing is read for a step its caller is not told of
    assert "tasks.categories" not in told(personal)
    assert told(admin)["tasks.categories"] is False

    tasks.rows, tasks.named, tasks.time_zone = ["a", "b"], ["kind"], "Europe/Paris"
    assert told(admin) == {
        "tasks.create": True,
        "tasks.categories": True,
        "tasks.time_zone": True,
        "tasks.habit": False,
    }
    tasks.rows.append("c")
    assert told(admin)["tasks.habit"] is True
    tasks.rows.clear()
    assert told(admin)["tasks.create"] is False  # what was deleted is missing again


# pack:first-steps:end


# pack:import-export:start
# ------------------------------------------------------------------- import-export.md, the format of a module's rows


def test_the_row_format_that_import_export_md_shows_writes_rows_and_reads_them_back() -> None:
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from app.kernel.authorization import ALL_ROLES, Permission
    from app.kernel.errors import InvalidRequestError
    from app.kernel.row_formats import RowFormats
    from app.modules.import_export.service import ImportExportService

    def clean_title(title: str) -> str:
        if not title.strip():
            raise InvalidRequestError("A task needs a title.")
        return title.strip()

    class Writes:
        @contextmanager
        def every_row_or_none(self, ctx: TenantContext) -> Iterator[None]:
            yield

    guide = shown("import-export.md", "row-format")
    guide["TASK_READ"] = Permission("tasks:read", personal=True, org_roles=ALL_ROLES)
    guide["TASK_CREATE"] = Permission("tasks:create", personal=True, org_roles=ALL_ROLES)
    guide["clean_title"] = clean_title
    tasks = guide["TasksService"]()
    made_at = datetime(2026, 12, 1, 9, 30, tzinfo=UTC)
    task = SimpleNamespace(id=uuid.UUID(int=1), title="Plan", due=date(2027, 1, 31), done=True, created_at=made_at)
    tasks.list = lambda ctx, limit, after: [task] if after is None else []
    created: list[tuple[Any, ...]] = []
    tasks.create = lambda ctx, title, due, done: created.append((title, due, done))
    formats = RowFormats()
    formats.register([tasks.row_format()])
    files = ImportExportService(
        formats,
        Writes(),
        _Limiter(),
        FrozenClock(),
        max_import_rows=10,
        max_export_rows=10,
        imports_per_user_per_hour=1,
        checks_per_user_per_minute=1,
        exports_per_user_per_minute=1,
        max_concurrent_runs=1,
    )
    ctx = TenantContext(user_id=uuid.uuid4(), external_user_id="user", kind=ContextKind.PERSONAL)

    exported = files.export(ctx, "tasks", None).content.decode("utf-8-sig")

    assert exported == (
        "title,due,done,id,created_at\r\n"
        '"Plan",2027-01-31,true,"00000000-0000-0000-0000-000000000001",2026-12-01T09:30:00+00:00\r\n'
    )
    assert files.import_rows(ctx, "tasks", exported + '"Call",,\r\n') == 2
    assert created == [("Plan", date(2027, 1, 31), True), ("Call", None, False)]
    refused = files.check(ctx, "tasks", "title,due\r\n   ,2027-01-31\r\n,2027-01-31\r\n")
    assert [(problem.row, problem.column, problem.message) for problem in refused.errors] == [
        (2, None, "A task needs a title."),
        (3, "title", "A value is required."),
    ]


# pack:import-export:end
