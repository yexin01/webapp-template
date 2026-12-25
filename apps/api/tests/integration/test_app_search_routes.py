"""The search over the application's rows, over HTTP (FIND-01, FIND-03, FIND-05): the permission, the bounds of a
request, the limit, the shape of the answer, and a source that fails, is slow or writes. What each real source finds
is in test_app_search_sources.py; the sources added here are fakes that read the database as the caller does."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.bootstrap import create_app
from app.kernel.authorization import Permission
from app.kernel.search_sources import MAX_WORDS, Found, SearchSource
from app.kernel.tenancy import Role, TenantContext
from app.modules.app_search.routes import Admission
from app.modules.identity.domain import ExternalMembership
from app.modules.projects.domain import PROJECT_DELETE, PROJECT_READ
from tests.conftest import Harness, superuser_query

pytestmark = pytest.mark.db

SEARCH = "/api/v1/search"
ACME, GLOBEX = "org_acme", "org_globex"
SECRET = "zebracrossing"  # a word no title, path or message of the application holds


def org_search(org: str) -> str:
    return f"/api/v1/orgs/{org}/search"


def ask(h: Harness, user: str = "user_alice", path: str = SEARCH, **body: Any) -> Any:
    return h.client.post(path, json={"query": "road", **body}, headers=h.login(user))


def create(h: Harness, name: str, user: str = "user_alice", org: str | None = None) -> str:
    path = "/api/v1/projects" if org is None else f"/api/v1/orgs/{org}/projects"
    created = h.client.post(path, json={"name": name}, headers=h.login(user))
    assert created.status_code == 201, created.text
    return str(created.json()["id"])


def group(response: Any, kind: str) -> dict[str, Any]:
    assert response.status_code == 200, response.text
    [found] = [g for g in response.json()["groups"] if g["kind"] == kind]
    return found  # type: ignore[no-any-return]


def kinds(response: Any) -> list[str]:
    assert response.status_code == 200, response.text
    return [g["kind"] for g in response.json()["groups"]]


def add_source(
    h: Harness,
    kind: str,
    search: Callable[[TenantContext, str, int], Sequence[Found]],
    permission: Permission = PROJECT_READ,
) -> None:
    """One more source in the running application, after those the modules declared."""
    h.container.app_search.sources.register(
        [SearchSource(kind=kind, label=kind.capitalize(), permission=permission, search=search, path="/dashboard")]
    )


def as_the_caller(h: Harness, statement: str, *params: Any) -> Callable[[TenantContext, str, int], list[Found]]:
    """A source that runs ``statement`` in a transaction of the caller's, as a module's repository would."""
    transactions = h.container.kernel.transactions(lambda conn: conn)

    def search(ctx: TenantContext, query: str, limit: int) -> list[Found]:
        with transactions.as_tenant(ctx) as t:
            t.repo.execute(statement, params)
        return []

    return search


# ---------------------------------------------------------------------------------------------------- the answer


def test_a_search_answers_the_callers_rows_by_kind_with_the_best_first(harness: Harness) -> None:
    """FIND-01, FIND-03, FIND-04, FIND-06: one group for each kind; a hit has an id, a title, a snippet, the path of
    the page that shows it and a time. Titles that begin with the query come first, then the newest."""
    crossroads = create(harness, "Crossroads")
    roadmap = create(harness, "Roadmap 2027")
    create(harness, "Budget")
    trip = create(harness, "ROAD trip")

    response = ask(harness, query="  Road ")

    assert set(response.json()) == {"groups"}
    projects = group(response, "projects")
    assert set(projects) == {"kind", "label", "hits", "more", "failed"}
    assert (projects["label"], projects["more"], projects["failed"]) == ("Projects", False, False)
    assert [(hit["id"], hit["title"]) for hit in projects["hits"]] == [
        (trip, "ROAD trip"),
        (roadmap, "Roadmap 2027"),
        (crossroads, "Crossroads"),
    ]
    first = projects["hits"][0]
    assert set(first) == {"id", "title", "snippet", "path", "updated_at"}
    assert (first["snippet"], first["path"]) == ("", "/dashboard")
    assert first["updated_at"].endswith("Z")


def test_the_groups_keep_the_order_the_modules_were_composed_in(harness: Harness) -> None:
    """FIND-01: the same order in every answer, with or without hits."""
    add_source(harness, "zzlast", lambda ctx, query, limit: [])
    declared = [source.kind for source in harness.container.app_search.sources.all()]
    assert declared[-1] == "zzlast"
    assert "projects" in declared
    assert kinds(ask(harness)) == declared
    assert kinds(ask(harness, kinds=list(reversed(declared)))) == declared


def test_a_kind_has_as_many_hits_as_asked_and_says_when_there_are_more(harness: Harness) -> None:
    """FIND-03: five hits unless the request asks for another number, up to twenty."""
    for n in range(7):
        create(harness, f"Road {n}")

    by_default = group(ask(harness), "projects")
    assert (len(by_default["hits"]), by_default["more"]) == (5, True)
    seven = group(ask(harness, limit=7), "projects")
    assert (len(seven["hits"]), seven["more"]) == (7, False)
    one = group(ask(harness, limit=1), "projects")
    assert ([hit["title"] for hit in one["hits"]], one["more"]) == (["Road 6"], True)
    assert len(group(ask(harness, limit=20), "projects")["hits"]) == 7


def test_only_the_kinds_asked_for_are_answered(harness: Harness) -> None:
    """FIND-03: a kind nobody declares is no error, and has no group."""
    create(harness, "Roadmap")
    assert kinds(ask(harness, kinds=["projects"])) == ["projects"]
    assert kinds(ask(harness, kinds=["projects", "unicorns", "projects"])) == ["projects"]
    assert kinds(ask(harness, kinds=["unicorns"])) == []
    assert "projects" in kinds(ask(harness, kinds=[]))  # none named: every kind


def test_no_source_at_all_answers_no_group(harness: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    """FIND-01: an application whose modules declare nothing still answers."""
    monkeypatch.setattr(harness.container.app_search.sources, "all", list)
    response = ask(harness)
    assert response.status_code == 200
    assert response.json() == {"groups": []}


def test_a_title_is_answered_as_one_line_of_plain_text_of_bounded_length(harness: Harness) -> None:
    """FIND-06: a source's title is text somebody wrote. Characters that hide or reorder text are taken out, a line
    break is a space, and what is too long is cut."""
    hidden = "Road\u202e reversed\u200b\nsecond line"

    def written_by_somebody(ctx: TenantContext, query: str, limit: int) -> list[Found]:
        when = harness.clock.now()
        return [Found("1", hidden, when), Found("2", "Road " + "x" * 400, when, snippet="<b>bold</b>\x07" * 100)]

    add_source(harness, "notes", written_by_somebody)

    first, second = group(ask(harness), "notes")["hits"]
    assert first["title"] == "Road reversed second line"
    assert (len(second["title"]), second["title"][-1]) == (200, "…")
    assert len(second["snippet"]) == 300
    assert "\x07" not in second["snippet"]
    assert second["snippet"].startswith("<b>bold</b>")  # markup is text: a client renders it as text


# ------------------------------------------------------------------------------------------- who may search what


def test_a_search_needs_a_signed_in_caller(harness: Harness) -> None:
    """FIND-03."""
    assert harness.client.post(SEARCH, json={"query": "road"}).status_code == 401
    assert harness.client.post(org_search(ACME), json={"query": "road"}).status_code == 401


def test_an_organization_member_searches_and_a_stranger_does_not(harness: Harness) -> None:
    """FIND-03, TEN-05: the organization route needs a membership; a stranger is answered like a missing route."""
    harness.directory.set("user_alice", [ExternalMembership(ACME, Role.MEMBER)])
    harness.directory.set("user_bob", [])
    create(harness, "Roadmap of Acme", org=ACME)

    assert [hit["title"] for hit in group(ask(harness, path=org_search(ACME)), "projects")["hits"]] == [
        "Roadmap of Acme"
    ]
    stranger = ask(harness, "user_bob", org_search(ACME))
    assert stranger.status_code == 404
    assert "Roadmap" not in stranger.text


def test_a_user_in_two_organizations_finds_the_rows_of_the_one_asked_in_only(harness: Harness) -> None:
    """FIND-02: the personal context and each organization are searched apart."""
    harness.directory.set("user_alice", [ExternalMembership(ACME, Role.ADMIN), ExternalMembership(GLOBEX, Role.ADMIN)])
    create(harness, "Roadmap of Alice")
    create(harness, "Roadmap of Acme", org=ACME)
    create(harness, "Roadmap of Globex", org=GLOBEX)

    def found(path: str) -> list[str]:
        return [hit["title"] for hit in group(ask(harness, path=path), "projects")["hits"]]

    assert found(SEARCH) == ["Roadmap of Alice"]
    assert found(org_search(ACME)) == ["Roadmap of Acme"]
    assert found(org_search(GLOBEX)) == ["Roadmap of Globex"]


def test_a_member_removed_between_two_searches_gets_no_more_of_the_organization(harness: Harness) -> None:
    """FIND-02, TEN-05: a member removed between two keystrokes."""
    harness.directory.set("user_alice", [ExternalMembership(ACME, Role.MEMBER)])
    create(harness, "Roadmap of Acme", org=ACME)
    assert len(group(ask(harness, path=org_search(ACME)), "projects")["hits"]) == 1

    harness.directory.set("user_alice", [])  # removed in Clerk, and the webhook brings the mirror up to date
    [(alice,)] = superuser_query(harness.database_url, "SELECT id FROM app.users WHERE clerk_user_id = 'user_alice'")
    harness.container.identity.resolver.refresh_memberships(alice, "user_alice")

    after = ask(harness, path=org_search(ACME))
    assert after.status_code == 404
    assert "Roadmap" not in after.text


def test_a_row_deleted_between_two_searches_is_not_found_again(harness: Harness) -> None:
    """FIND-02: a row deleted between the search and the click."""
    doomed = create(harness, "Roadmap to delete")
    assert len(group(ask(harness), "projects")["hits"]) == 1
    assert harness.client.delete(f"/api/v1/projects/{doomed}", headers=harness.login("user_alice")).status_code == 204
    assert group(ask(harness), "projects")["hits"] == []


def test_a_kind_whose_permission_the_callers_role_lacks_has_no_group(harness: Harness) -> None:
    """FIND-01, FIND-02: the permission that reads the rows decides. The group is absent, not empty, and the source
    is not asked. Deleting projects is an admin's, so a source that needs it stands for a kind members may not read."""
    asked: list[Role | None] = []

    def admins_only(ctx: TenantContext, query: str, limit: int) -> list[Found]:
        asked.append(ctx.role)
        return [Found("1", "Road of the admins", harness.clock.now())]

    harness.directory.set("user_alice", [ExternalMembership(ACME, Role.MEMBER)])
    harness.directory.set("user_bob", [ExternalMembership(ACME, Role.ADMIN)])
    add_source(harness, "secrets", admins_only, PROJECT_DELETE)

    as_member = ask(harness, "user_alice", org_search(ACME))
    assert "secrets" not in kinds(as_member)
    assert "Road of the admins" not in as_member.text
    assert kinds(ask(harness, "user_alice", org_search(ACME), kinds=["secrets"])) == []
    assert asked == []
    assert [hit["title"] for hit in group(ask(harness, "user_bob", org_search(ACME)), "secrets")["hits"]] == [
        "Road of the admins"
    ]
    assert asked == [Role.ADMIN]


# ------------------------------------------------------------------------------------------------------ the bounds

OUTSIDE = [
    {"query": "a"},
    {"query": "猫"},
    {"query": "e\u0301"},  # one character once composed
    {"query": ""},
    {"query": "   \t\n "},
    {"query": "\u200b\u2060\u202e"},
    {"query": "x" * 201},
    {"query": "\u0301" * 201},
    {"query": "x" * 1001},
    {"query": "ro\x00ad"},
    {"query": " ".join(f"w{n}" for n in range(MAX_WORDS + 1))},
    {"query": 12},
    {"query": ["road"]},
    {"query": "ok", "limit": 0},
    {"query": "ok", "limit": 21},
    {"query": "ok", "limit": "many"},
    {"query": "ok", "kinds": [f"k{n}" for n in range(21)]},
    {"query": "ok", "kinds": ["Projects"]},
    {"query": "ok", "kinds": ["my projects"]},
    {"query": "ok", "kinds": [""]},
    {"query": "ok", "kinds": "projects"},
    {"query": "ok", "kinds": ["pro\x00jects"]},
    {"query": "ok", "unknown": 1},
    {},
]


@pytest.mark.parametrize("body", OUTSIDE, ids=lambda body: str(body)[:60])
def test_a_request_outside_the_bounds_is_refused_before_anything_counts(
    make_harness: Callable[..., Harness], body: dict[str, Any]
) -> None:
    """FIND-03: a 422 asks no source and uses nothing of the user's allowance."""
    h = make_harness({"app_search_searches_per_user_per_minute": 1})
    asked: list[str] = []
    add_source(h, "watched", lambda ctx, query, limit: asked.append(query) or [])

    refused = h.client.post(SEARCH, json=body, headers=h.login("user_alice"))

    assert refused.status_code == 422
    assert refused.json()["code"] == "VALIDATION_FAILED"
    assert asked == []
    assert ask(h).status_code == 200  # the one search of this minute was not used up


def test_a_body_that_cannot_be_read_is_refused_and_counts_nothing(make_harness: Callable[..., Harness]) -> None:
    """FIND-03, API-02: bytes that are not UTF-8 are no JSON a search could be read from. Both routes answer 400
    INVALID_REQUEST, as every route with a body does, without the bytes, and the user's allowance is untouched."""
    h = make_harness({"app_search_searches_per_user_per_minute": 1})
    h.directory.set("user_alice", [ExternalMembership(ACME, Role.MEMBER)])
    asked: list[str] = []
    add_source(h, "watched", lambda ctx, query, limit: asked.append(query) or [])
    unreadable = {**h.login("user_alice"), "Content-Type": "application/json"}

    for path in (SEARCH, org_search(ACME)):
        refused = h.client.post(path, content=b'{"query": "ro\xff\xfead"}', headers=unreadable)
        assert (refused.status_code, refused.json()["code"]) == (400, "INVALID_REQUEST"), path
        assert "ro" not in refused.json()["detail"], path

    assert asked == []
    assert ask(h).status_code == 200  # the one search of this minute was not used up


@pytest.mark.parametrize(
    "query",
    [
        "ab",
        "猫猫",
        "x" * 200,
        " " * 50 + "x" * 200 + " " * 50,
        ("e\u0301") * 200,  # 400 code points, 200 characters
        "\u0301" * 200,  # 200 combining marks
        "ab " * 50,  # one word fifty times
        " ".join(f"w{n}" for n in range(MAX_WORDS)),
        "%_\\",
        "'; DROP TABLE app.projects; --",
        '"quoted" OR 1=1',
        "\u05e9\u05dc\u05d5\u05dd \u0645\u0631\u062d\u0628\u0627",  # right to left
        "a\u200cb",  # a joiner a script needs
        "\U0001d49c\U0001d4b7",  # outside the basic plane
    ],
    ids=lambda query: ascii(query)[:40],
)
def test_a_query_within_the_bounds_is_searched_whatever_it_holds(harness: Harness, query: str) -> None:
    """FIND-03, FIND-04: quotes, operators, the wildcards of LIKE, a backslash, combining marks and scripts that
    read from the right are only text to look for. Every source answers, and nothing was dropped."""
    create(harness, "Roadmap")
    response = ask(harness, query=query)
    assert response.status_code == 200, response.text
    assert all(g["failed"] is False for g in response.json()["groups"])
    assert group(response, "projects")["hits"] == []
    assert group(ask(harness, query="roadmap"), "projects")["hits"] != []  # the table is still there


def test_a_refusal_never_repeats_the_query(harness: Harness) -> None:
    """FIND-03: the answer to a query that is too long names the field and the rule, not what was typed."""
    refused = harness.client.post(SEARCH, json={"query": f"{SECRET} " * 30}, headers=harness.login("user_alice"))
    assert refused.status_code == 422
    assert SECRET not in refused.text
    [error] = refused.json()["errors"]
    assert error["loc"] == ["body", "query"]
    # The rule alone, in the words the search box shows next to its field.
    assert error["msg"] == "A search has 2 to 200 characters."


@pytest.mark.parametrize(
    ("body", "field", "rule"),
    [
        ({"query": "x"}, "query", "A search has 2 to 200 characters."),
        (
            {"query": " ".join(f"w{n}" for n in range(MAX_WORDS + 1))},
            "query",
            "A search has at most 10 different words.",
        ),
        ({"query": "ok", "kinds": ["Projects"]}, "kinds", "A kind is a lower-case word, such as projects."),
        ({"query": "ok", "kinds": [f"k{n}" for n in range(21)]}, "kinds", "Name at most 20 kinds."),
    ],
    ids=["too short", "too many words", "not a kind", "too many kinds"],
)
def test_a_refusal_is_the_rule_in_plain_words(harness: Harness, body: dict[str, Any], field: str, rule: str) -> None:
    """FIND-03, FIND-06: the search box shows this sentence next to its field, so it is the rule and nothing more:
    no prefix of the validation library, and nothing of what was sent."""
    refused = harness.client.post(SEARCH, json=body, headers=harness.login("user_alice"))
    assert refused.status_code == 422
    assert [(error["loc"], error["msg"]) for error in refused.json()["errors"]] == [(["body", field], rule)]


# ------------------------------------------------------------------------------------------------------- the limit


def test_a_user_past_the_searches_per_minute_waits(make_harness: Callable[..., Harness]) -> None:
    """FIND-03: 429 with Retry-After; the personal context and every organization share one allowance, and another
    user has their own."""
    h = make_harness({"app_search_searches_per_user_per_minute": 2})
    h.directory.set("user_alice", [ExternalMembership(ACME, Role.MEMBER)])
    asked: list[str] = []
    add_source(h, "watched", lambda ctx, query, limit: asked.append(query) or [])

    assert ask(h).status_code == 200
    assert ask(h, path=org_search(ACME)).status_code == 200
    for path in (SEARCH, org_search(ACME)):
        refused = ask(h, path=path)
        assert refused.status_code == 429
        assert refused.json()["code"] == "RATE_LIMITED"
        assert int(refused.headers["Retry-After"]) >= 1
    assert len(asked) == 2  # a refused search asks no source
    assert ask(h, "user_bob").status_code == 200


def test_the_default_allowance_is_the_documented_one(harness: Harness) -> None:
    """§15.3: 120 searches per user per minute."""
    assert harness.container.settings.app_search_searches_per_user_per_minute == 120


# ---------------------------------------------------------------------------------- a source that fails, alone


def test_a_source_that_raises_fails_alone(harness: Harness) -> None:
    """FIND-05: its group says so; the other kinds answer in the same response."""

    def broken(ctx: TenantContext, query: str, limit: int) -> list[Found]:
        raise RuntimeError("boom")

    create(harness, "Roadmap")
    add_source(harness, "broken", broken)

    response = ask(harness)

    assert response.status_code == 200
    assert group(response, "broken") == {
        "kind": "broken",
        "label": "Broken",
        "hits": [],
        "more": False,
        "failed": True,
    }
    assert [hit["title"] for hit in group(response, "projects")["hits"]] == ["Roadmap"]


def test_a_source_that_is_slow_is_cancelled_alone_and_the_next_search_works(
    make_harness: Callable[..., Harness], caplog: pytest.LogCaptureFixture
) -> None:
    """FIND-05: a statement that outlasts the source's timeout is cancelled by the server. Its group failed, the
    kinds after it answered, and the connection it used serves the next search. (The timeout is 200 ms here, two
    seconds in the application.)"""
    h = make_harness(app_search_source_timeout_ms=200)
    add_source(h, "sleepers", as_the_caller(h, "SELECT pg_sleep(30)"))
    add_source(h, "after", lambda ctx, query, limit: [Found("1", "Road after the sleeper", h.clock.now())])
    create(h, "Roadmap")

    started = time.monotonic()
    with caplog.at_level(logging.WARNING):
        response = ask(h)
    took = time.monotonic() - started

    assert took < 10, f"the sleeping source was not cancelled: the search took {took:.1f} s"
    assert group(response, "sleepers")["failed"] is True
    assert [hit["title"] for hit in group(response, "projects")["hits"]] == ["Roadmap"]
    assert [hit["title"] for hit in group(response, "after")["hits"]] == ["Road after the sleeper"]
    [failure] = [r for r in caplog.records if r.getMessage() == "app_search_source_failed"]
    assert (failure.kind, failure.sqlstate) == ("sleepers", "57014")  # type: ignore[attr-defined]
    # The pool has every connection back, in a state that works.
    for _ in range(h.container.settings.database_pool_max_size + 1):
        assert [hit["title"] for hit in group(ask(h, kinds=["projects"]), "projects")["hits"]] == ["Roadmap"]


def test_the_sources_timeout_is_two_seconds(harness: Harness) -> None:
    """FIND-05, §15.3: what the application runs with, read in a source's own transaction."""
    seen: list[str] = []
    transactions = harness.container.kernel.transactions(lambda conn: conn)

    def looking(ctx: TenantContext, query: str, limit: int) -> list[Found]:
        with transactions.as_tenant(ctx) as t:
            [(timeout,)] = t.repo.execute("SELECT setting FROM pg_settings WHERE name = 'statement_timeout'").fetchall()
            seen.append(timeout)
        return []

    add_source(harness, "looking", looking)
    assert group(ask(harness), "looking")["failed"] is False
    assert seen == ["2000"]


def test_a_source_that_writes_fails_and_writes_nothing(harness: Harness) -> None:
    """FIND-02, FIND-05: a search only reads. A source whose use case writes is refused by the database, alone."""
    alice = harness.context("user_alice").user_id
    writer = as_the_caller(
        harness,
        "INSERT INTO app.projects (owner_user_id, created_by, name) VALUES (%s, %s, 'Road written by a search')",
        alice,
        alice,
    )
    add_source(harness, "writers", writer)

    response = ask(harness)

    assert group(response, "writers")["failed"] is True
    assert group(response, "projects")["failed"] is False
    assert superuser_query(harness.database_url, "SELECT count(*) FROM app.projects") == [(0,)]


def test_the_query_reaches_no_log_line_also_when_a_source_fails(
    harness: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    """FIND-03: neither the request's own lines nor the line of a failed source hold what was searched for, and a
    database error that quotes a parameter is logged by its type alone."""

    def quoting(ctx: TenantContext, query: str, limit: int) -> list[Found]:
        raise psycopg.DataError(f"invalid input: {query}")

    create(harness, "Roadmap")
    add_source(harness, "quoting", quoting)

    with caplog.at_level(logging.DEBUG):
        response = ask(harness, query=f"{SECRET} road")

    assert group(response, "quoting")["failed"] is True
    assert SECRET not in response.text
    assert any(r.getMessage() == "app_search_source_failed" for r in caplog.records)
    for record in caplog.records:
        assert SECRET not in record.getMessage(), record.name
        assert not any(SECRET in str(value) for value in vars(record).values()), record.name


# ------------------------------------------------------------------------------------------------------ the places


class Held:
    """A source that waits until the test lets it go."""

    def __init__(self) -> None:
        self.entered, self.release = threading.Event(), threading.Event()

    def search(self, ctx: TenantContext, query: str, limit: int) -> list[Found]:
        self.entered.set()
        self.release.wait(10)
        return []


@contextmanager
def one_event_loop(h: Harness) -> Iterator[TestClient]:
    """A client whose requests share one event loop, and so one gate, as a server's do. The harness's own client
    runs each request on a loop of its own, where no search would ever wait for another's place."""
    with TestClient(create_app(h.container), raise_server_exceptions=False) as client:
        yield client


@contextmanager
def a_search_held(client: TestClient, held: Held, headers: dict[str, str]) -> Iterator[None]:
    """Inside the block, a search of the caller's waits in the source ``held``, with its place."""
    statuses: list[int] = []
    waiting = threading.Thread(
        target=lambda: statuses.append(client.post(SEARCH, json={"query": "road"}, headers=headers).status_code)
    )
    waiting.start()
    try:
        assert held.entered.wait(10)
        yield
    finally:
        held.release.set()
        waiting.join(10)
    assert statuses == [200]


def test_a_search_that_finds_no_place_is_refused_and_uses_none_of_the_allowance(
    make_harness: Callable[..., Harness],
) -> None:
    """FIND-03, FIND-05: the searches under way are bounded, as request transactions are. One past the places waits
    without a thread or a connection, then gets 503; it is counted only once it has its place, and a caller
    without a valid token never waits for one."""
    h = make_harness({"app_search_searches_per_user_per_minute": 1}, app_search_admission=Admission(1, 0.3))
    held = Held()
    add_source(h, "held", held.search)
    alice, bob = h.login("user_alice"), h.login("user_bob")
    road = {"query": "road"}

    with one_event_loop(h) as client:
        with a_search_held(client, held, alice):
            refused = client.post(SEARCH, json=road, headers=bob)
            assert (refused.status_code, refused.json()["code"]) == (503, "DEPENDENCY_UNAVAILABLE")
            unsigned = client.post(SEARCH, json=road, headers={"Authorization": "Bearer not-a-token"})
            assert unsigned.status_code == 401
        # Bob's one search of this minute is still his: the refused one was never counted.
        assert client.post(SEARCH, json=road, headers=bob).status_code == 200
        assert client.post(SEARCH, json=road, headers=bob).status_code == 429


def test_a_search_gives_its_place_back_however_it_ends(make_harness: Callable[..., Harness]) -> None:
    """Answered, refused for its body, for the user's limit, or with a source that failed: the next search finds
    the only place free."""
    h = make_harness({"app_search_searches_per_user_per_minute": 2}, app_search_admission=Admission(1, 0.3))

    def broken(ctx: TenantContext, query: str, limit: int) -> list[Found]:
        raise RuntimeError("boom")

    add_source(h, "broken", broken)
    alice, bob = h.login("user_alice"), h.login("user_bob")

    with one_event_loop(h) as client:
        sent = [
            client.post(SEARCH, json={"query": "road"}, headers=alice),
            client.post(SEARCH, json={"query": "r"}, headers=alice),  # too short
            client.post(SEARCH, json={"query": "road"}, headers=alice),
            client.post(SEARCH, json={"query": "road"}, headers=alice),  # past Alice's two a minute
            client.post(SEARCH, json={"query": "road"}, headers=bob),
        ]
    assert [response.status_code for response in sent] == [200, 422, 200, 429, 200]
    assert group(sent[-1], "broken")["failed"] is True
