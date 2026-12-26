"""The flags pack against the database (FLAG-02 to FLAG-07): what operators override, who sees it, who may change
it, and what happens when the store cannot be read."""

# No ``from __future__ import annotations`` here: FastAPI evaluates the dependencies of the probe route below.

import logging
from collections.abc import Callable
from typing import Annotated, Any
from uuid import UUID, uuid4

import pytest
from fastapi import APIRouter, Depends

from app.kernel.flags import Flag
from app.kernel.tenancy import Role, TenantContext
from app.modules.flags.adapters import PgFlagRepository
from app.modules.flags.domain import MAX_TARGETS, bucket
from app.modules.identity.adapters.clerk import ClerkWebhookVerifier
from app.modules.identity.domain import ExternalMembership
from tests.conftest import Harness, superuser_query
from tests.integration.test_platform import SVIX_SECRET, clerk_send

pytestmark = pytest.mark.db

ORG = "org_acme"
OPERATOR = "user_op"
SETTINGS = {"diagnostics_operator_ids": OPERATOR}
SHOWN = Flag("tests.shown", "A flag the browser may see.", browser_visible=True)
HIDDEN = Flag("tests.hidden", "A flag no browser may see.")
ON = Flag("tests.on", "A flag that is on until an operator says otherwise.", default=True)
RULES = "/api/v1/flags/overrides"

Make = Callable[..., Harness]


def world(make_harness: Make, settings: dict[str, Any] | None = None, **container: Any) -> Harness:
    h: Harness = make_harness({**SETTINGS, **(settings or {})}, **container)
    h.container.kernel.flag_registry.register([SHOWN, HIDDEN])
    h.directory.set("user_a", [ExternalMembership(ORG, Role.ADMIN)])
    h.directory.set("user_b", [ExternalMembership(ORG, Role.MEMBER)])
    return h


def rule(**said: Any) -> dict[str, Any]:
    return {"everyone": None, "percentage": None, "users": [], "organizations": [], "replaces": None, **said}


def revision(h: Harness, key: str = "tests.shown") -> str | None:
    found = superuser_query(h.database_url, "SELECT revision::text FROM app.flag_overrides WHERE key = %s", (key,))
    return str(found[0][0]) if found else None


def put(h: Harness, key: str = "tests.shown", user: str = OPERATOR, **said: Any) -> Any:
    """A change made from what is stored now, unless ``replaces`` says from what it was made."""
    said.setdefault("replaces", revision(h, key))
    return h.client.put(f"{RULES}/{key}", json=rule(**said), headers=h.login(user))


def stored(h: Harness, key: str = "tests.shown", **said: Any) -> None:
    assert put(h, key, **said).status_code == 200


def test_a_rule_for_organizations_outlives_the_deletion_of_a_user(make_harness: Make) -> None:
    h = world(make_harness, identity_webhook_verifier=ClerkWebhookVerifier(SVIX_SECRET))
    gone, organization = user_id(h, "user_a"), str(uuid4())
    stored(h, SHOWN.key, users=[gone])
    stored(h, HIDDEN.key, organizations=[organization])
    assert clerk_send(h, "user.deleted", {"id": "user_a", "deleted": True}).json()["status"] == "processed"
    h.container.kernel.outbox.drain()
    assert rows(h) == [("tests.hidden", None, None, [], [organization])]


def delete(h: Harness, key: str = "tests.shown", user: str = OPERATOR, replaces: str | None = None) -> Any:
    """A deletion of what is stored now, unless ``replaces`` says what it was made from. Where nothing is stored it
    names some revision, as a page loaded while there was a rule would."""
    replaces = replaces or revision(h, key) or str(uuid4())
    return h.client.delete(f"{RULES}/{key}", params={"replaces": replaces}, headers=h.login(user))


def value(h: Harness, user: str = "user_a", org: str | None = None, key: str = "tests.shown") -> bool:
    path = "/api/v1/flags" if org is None else f"/api/v1/orgs/{org}/flags"
    response = h.client.get(path, headers=h.login(user))
    assert response.status_code == 200, response.text
    return bool(response.json()["flags"][key])


def user_id(h: Harness, user: str) -> str:
    return str(h.client.get("/api/v1/me", headers=h.login(user)).json()["user_id"])


def org_id(h: Harness, org: str = ORG) -> str:
    value(h, org=org)  # the app knows an organization from the first request made in it
    return str(
        superuser_query(h.database_url, "SELECT id FROM app.organizations WHERE clerk_org_id = %s", (org,))[0][0]
    )


def rows(h: Harness) -> list[tuple[Any, ...]]:
    return superuser_query(
        h.database_url,
        "SELECT key, everyone, percentage, users::text[], organizations::text[] FROM app.flag_overrides ORDER BY key",
    )


def audit(h: Harness) -> list[tuple[Any, ...]]:
    return superuser_query(
        h.database_url,
        "SELECT u.clerk_user_id, a.org_id, a.action, a.target_type, a.target_id, a.outcome FROM app.audit_log a "
        "LEFT JOIN app.users u ON u.id = a.actor_user_id WHERE a.action LIKE 'flag:%%' ORDER BY a.id",
    )


# -- Who a rule turns a flag on for (FLAG-02, FLAG-03) ---------------------------------------------------------------


def test_an_operator_turns_a_flag_on_and_off_for_everyone_and_deleting_the_rule_gives_the_default_back(
    make_harness: Make,
) -> None:
    h = world(make_harness)
    assert (value(h), value(h, org=ORG)) == (False, False)
    stored(h, everyone=True)
    assert (value(h), value(h, org=ORG), value(h, "user_b")) == (True, True, True)
    stored(h, everyone=False, percentage=100, users=[user_id(h, "user_a")])
    assert (value(h), value(h, org=ORG)) == (False, False)
    assert delete(h).status_code == 204
    assert (value(h), rows(h)) == (False, [])


def test_a_targeted_user_gets_it_in_every_context_and_a_targeted_organization_only_in_its_own(
    make_harness: Make,
) -> None:
    h = world(make_harness)
    stored(h, users=[user_id(h, "user_a")])
    assert (value(h, "user_a"), value(h, "user_a", org=ORG)) == (True, True)
    assert (value(h, "user_b"), value(h, "user_b", org=ORG)) == (False, False)
    stored(h, organizations=[org_id(h)])
    assert (value(h, "user_a"), value(h, "user_a", org=ORG)) == (False, True)
    assert (value(h, "user_b"), value(h, "user_b", org=ORG)) == (False, True)


def test_a_percentage_is_of_the_organization_in_its_context_and_of_the_user_in_the_personal_one(
    make_harness: Make,
) -> None:
    h = world(make_harness)
    person, organization = UUID(user_id(h, "user_a")), UUID(org_id(h))
    for percentage in (
        0,
        bucket(SHOWN.key, person),
        bucket(SHOWN.key, person) + 1,
        bucket(SHOWN.key, organization) + 1,
    ):
        percentage = min(percentage, 100)
        stored(h, percentage=percentage)
        assert value(h, "user_a") is (bucket(SHOWN.key, person) < percentage)
        in_org = bucket(SHOWN.key, organization) < percentage
        # Both members of the organization get the same answer, whoever they are.
        assert (value(h, "user_a", org=ORG), value(h, "user_b", org=ORG)) == (in_org, in_org)


def test_a_module_asks_the_kernel_and_gets_the_rule(make_harness: Make) -> None:
    h = world(make_harness)
    ctx = h.context("user_a")
    assert h.container.kernel.flags.is_on(ctx, HIDDEN.key) is False
    stored(h, HIDDEN.key, users=[str(ctx.user_id)])
    assert h.container.kernel.flags.is_on(ctx, HIDDEN.key) is True
    assert h.container.kernel.flags.values(ctx, [HIDDEN.key, SHOWN.key]) == {HIDDEN.key: True, SHOWN.key: False}


def test_a_flag_the_browser_may_not_see_is_in_no_answer_but_an_operators(make_harness: Make) -> None:
    h = world(make_harness)
    everyone = user_id(h, "user_a")
    stored(h, HIDDEN.key, everyone=True, users=[everyone])
    for path in ("/api/v1/flags", f"/api/v1/orgs/{ORG}/flags"):
        response = h.client.get(path, headers=h.login("user_a"))
        assert response.status_code == 200
        assert "tests.hidden" not in response.text
    refused = h.client.get(RULES, headers=h.login("user_a"))
    assert refused.status_code == 404
    assert "tests.hidden" not in refused.text
    listed = h.client.get(RULES, headers=h.login(OPERATOR)).json()["flags"]
    assert HIDDEN.key in [flag["key"] for flag in listed]


def test_nothing_is_cached_between_requests(make_harness: Make) -> None:
    h = world(make_harness)
    assert value(h) is False
    superuser_query(
        h.database_url,
        "INSERT INTO app.flag_overrides (key, everyone, changed_at) VALUES (%s, true, now()) RETURNING key",
        (SHOWN.key,),
    )
    assert value(h) is True


def test_one_read_of_the_store_answers_any_number_of_flags(make_harness: Make, monkeypatch: pytest.MonkeyPatch) -> None:
    h = world(make_harness)
    asked: list[list[str]] = []
    match = PgFlagRepository.match

    def counting(self: PgFlagRepository, keys: Any, *args: Any) -> Any:
        asked.append(sorted(keys))
        return match(self, keys, *args)

    monkeypatch.setattr(PgFlagRepository, "match", counting)
    value(h)
    assert len(asked) == 1
    assert {SHOWN.key, "flags.preview"} <= set(asked[0])


# -- A read that fails (FLAG-06) -------------------------------------------------------------------------------------


def test_a_read_that_fails_answers_the_default_and_logs_it_without_the_message(
    make_harness: Make, caplog: pytest.LogCaptureFixture
) -> None:
    h = world(make_harness)
    h.container.kernel.flag_registry.register([ON])
    stored(h, everyone=True)
    ctx = h.context("user_a")
    superuser_query(h.database_url, "REVOKE SELECT ON app.flag_overrides FROM app_worker")
    try:
        caplog.set_level(logging.WARNING)
        assert value(h) is False
        assert h.container.kernel.flags.values(ctx, [SHOWN.key, ON.key]) == {SHOWN.key: False, ON.key: True}
    finally:
        superuser_query(h.database_url, "GRANT SELECT ON app.flag_overrides TO app_worker")
    failed = [r for r in caplog.records if r.getMessage() == "flag_read_failed"]
    assert len(failed) == 2
    assert vars(failed[0])["error_type"] == "InsufficientPrivilege"
    assert "permission denied" not in str(vars(failed[0]))
    assert value(h) is True


def test_a_failed_read_leaves_a_requests_transaction_as_it_was(make_harness: Make) -> None:
    """A module asks about a flag inside its own block of a request-scoped route: the read runs apart, so its failure
    costs the request nothing and what the request wrote before and after it is committed."""
    h = world(make_harness)
    kernel = h.container.kernel
    auth = h.container.identity.auth
    projects = kernel.transactions(lambda conn: conn)
    router = APIRouter(dependencies=[Depends(auth.authenticate), Depends(kernel.request_transaction, scope="function")])

    @router.get("/probe/flag")
    def probe(ctx: Annotated[TenantContext, Depends(auth.personal)]) -> dict[str, Any]:
        with projects.as_tenant(ctx) as t:
            t.repo.execute(
                "INSERT INTO app.projects (owner_user_id, created_by, name) VALUES (%s, %s, 'before')",
                (ctx.user_id, ctx.user_id),
            )
            on = kernel.flags.is_on(ctx, SHOWN.key)
            (seen,) = t.repo.execute("SELECT count(*) FROM app.projects").fetchone()
        return {"on": on, "seen": seen}

    h.client.app.include_router(router, prefix="/api/v1")  # type: ignore[attr-defined]
    user_id(h, "user_a")
    superuser_query(h.database_url, "REVOKE SELECT ON app.flag_overrides FROM app_worker")
    try:
        response = h.client.get("/api/v1/probe/flag", headers=h.login("user_a"))
    finally:
        superuser_query(h.database_url, "GRANT SELECT ON app.flag_overrides TO app_worker")
    assert (response.status_code, response.json()) == (200, {"on": False, "seen": 1})
    assert superuser_query(h.database_url, "SELECT name FROM app.projects") == [("before",)]


def test_no_request_role_can_read_or_change_a_rule(harness: Harness) -> None:
    privileges = superuser_query(
        harness.database_url,
        "SELECT has_table_privilege(role, 'app.flag_overrides', 'SELECT,INSERT,UPDATE,DELETE') "
        "OR has_any_column_privilege(role, 'app.flag_overrides', 'SELECT,INSERT,UPDATE') "
        "FROM unnest(ARRAY['app_api', 'app_login']) AS role",
    )
    assert privileges == [(False,), (False,)]


# -- Operators only (FLAG-04) ----------------------------------------------------------------------------------------


def shape(response: Any) -> tuple[int, dict[str, Any]]:
    """What a refusal says, without the request's own ID."""
    return response.status_code, {k: v for k, v in response.json().items() if k != "request_id"}


def test_the_operator_routes_answer_404_to_everyone_else_before_anything_sent_is_read(make_harness: Make) -> None:
    h = world(make_harness)
    b = h.login("user_b")
    answers = [
        h.client.get(RULES, headers=b),
        h.client.put(f"{RULES}/tests.shown", json=rule(everyone=True), headers=b),
        h.client.put(f"{RULES}/tests.shown", json={}, headers=b),
        h.client.put(f"{RULES}/tests.shown", json=rule(percentage=500, users=["x"]), headers=b),
        h.client.put(f"{RULES}/{HIDDEN.key}", json=rule(everyone=True), headers=b),
        h.client.put(f"{RULES}/tests.nobody", json=rule(everyone=True), headers=b),
        h.client.put(f"{RULES}/Not%20A%20Key", json=rule(), headers=b),
        h.client.delete(f"{RULES}/tests.shown", headers=b),
        h.client.delete(f"{RULES}/{HIDDEN.key}", headers=b),
        h.client.delete(f"{RULES}/tests.nobody", headers=b),
        h.client.delete(f"{RULES}/{'x' * 200}", headers=b),
        h.client.delete(f"{RULES}/tests.shown?replaces={uuid4()}", headers=b),
        h.client.delete(f"{RULES}/tests.shown?replaces=yesterday", headers=b),
    ]
    # The answer every operator route gives anyone else.
    expected = shape(h.client.get("/api/v1/diagnostics/integrations", headers=b))
    assert expected[0] == 404
    assert [shape(answer) for answer in answers] == [expected] * len(answers)
    assert rows(h) == []


def test_a_body_that_is_not_json_is_refused_like_on_any_route_with_one(make_harness: Make) -> None:
    """The framework reads the body before any dependency runs, so this refusal comes before the operator policy, as
    it comes before the session check on every route with a body. It names nothing of a flag, and changes nothing."""
    h = world(make_harness)
    json_type = {"Content-Type": "application/json"}
    for content, status in ((b"{", 422), (b'{"everyone": "\xff"}', 400)):
        flags = h.client.put(f"{RULES}/tests.shown", content=content, headers={**h.login("user_b"), **json_type})
        other = h.client.post("/api/v1/projects", content=content, headers=json_type)  # not even signed in
        assert (flags.status_code, other.status_code) == (status, status)
        assert "tests." not in flags.text
    assert (rows(h), audit(h)) == ([], [])


def test_every_change_and_every_refusal_is_audited_with_its_request(make_harness: Make) -> None:
    h = world(make_harness)
    a = h.login(OPERATOR)
    tagged = {**a, "X-Request-ID": "req-flag-change-1"}
    assert h.client.put(f"{RULES}/tests.shown", json=rule(everyone=True), headers=tagged).status_code == 200
    assert delete(h).status_code == 204
    assert h.client.put(f"{RULES}/tests.shown", json=rule(), headers=h.login("user_b")).status_code == 404
    assert h.client.delete(f"{RULES}/tests.nobody%00", headers=h.login("user_b")).status_code == 404
    assert audit(h) == [
        (OPERATOR, None, "flag:update", "flag", "tests.shown", "succeeded"),
        (OPERATOR, None, "flag:clear", "flag", "tests.shown", "succeeded"),
        ("user_b", None, "flag:update", "flag", "tests.shown", "denied"),
        ("user_b", None, "flag:clear", "flag", None, "denied"),  # a key no flag declares is not kept
    ]
    assert superuser_query(
        h.database_url, "SELECT request_id FROM app.audit_log WHERE action = 'flag:update' AND outcome = 'succeeded'"
    ) == [("req-flag-change-1",)]


def test_a_refused_read_writes_nothing_and_refused_changes_are_bounded(make_harness: Make) -> None:
    h = world(make_harness, {"writes_per_user_per_minute": 2})
    b = h.login("user_b")
    assert h.client.get(RULES, headers=b).status_code == 404
    assert audit(h) == []
    statuses = [h.client.put(f"{RULES}/tests.shown", json=rule(), headers=b).status_code for _ in range(5)]
    assert statuses == [404] * 5  # never a 429, which would tell that the route is there
    assert len(audit(h)) == 2


def test_an_operators_write_counts_against_their_write_limit_after_the_policy(make_harness: Make) -> None:
    h = world(make_harness, {"writes_per_user_per_minute": 1})
    created = h.client.post("/api/v1/projects", json={"name": "one"}, headers=h.login(OPERATOR))
    assert created.status_code == 201
    refused = put(h, everyone=True)
    assert (refused.status_code, refused.json()["code"]) == (429, "RATE_LIMITED")
    assert int(refused.headers["retry-after"]) >= 1
    assert delete(h).status_code == 429
    assert rows(h) == []


def test_a_session_someone_else_started_is_no_operator(make_harness: Make) -> None:
    h = world(make_harness, {"clerk_allow_impersonation": True})
    support = h.login(OPERATOR, actor="user_support")
    assert h.client.get(RULES, headers=support).status_code == 404
    assert h.client.put(f"{RULES}/tests.shown", json=rule(everyone=True), headers=support).status_code == 404
    assert rows(h) == []
    assert [entry[2:] for entry in audit(h)] == [("flag:update", "flag", "tests.shown", "denied")]


def test_with_diagnostics_off_no_one_manages_flags_and_stored_rules_still_apply(make_harness: Make) -> None:
    h = world(make_harness, {"diagnostics_enabled": False})
    a = h.login(OPERATOR)
    assert h.client.get(RULES, headers=a).status_code == 404
    assert put(h, everyone=True).status_code == 404
    superuser_query(
        h.database_url,
        "INSERT INTO app.flag_overrides (key, everyone, changed_at) VALUES (%s, true, now()) RETURNING key",
        (SHOWN.key,),
    )
    assert value(h) is True


# -- What an operator may store (FLAG-02, FLAG-04) ----------------------------------------------------------


@pytest.mark.parametrize("said", [{"everyone": True}, {}], ids=["changes", "empties"])
def test_a_change_made_from_a_rule_that_has_changed_since_is_refused(make_harness: Make, said: dict[str, Any]) -> None:
    """Two operators on one flag: the one who loaded first does not undo what the other did since, such as turning it
    off for everyone."""
    h = world(make_harness)
    stored(h, percentage=50)
    loaded = revision(h)
    stored(h, everyone=False)
    kept = (rows(h), audit(h))
    for replaces in (loaded, None, str(uuid4())):
        refused = put(h, replaces=replaces, **said)
        assert (refused.status_code, refused.json()["code"]) == (409, "CONFLICT")
    assert (rows(h), audit(h)) == kept
    assert value(h) is False
    assert put(h, **said).status_code == 200


def test_a_rule_deleted_since_it_was_loaded_is_not_brought_back(make_harness: Make) -> None:
    h = world(make_harness)
    stored(h, percentage=50)
    loaded = revision(h)
    assert delete(h).status_code == 204
    assert put(h, percentage=60, replaces=loaded).status_code == 409
    assert rows(h) == []


def test_a_deletion_made_from_a_rule_that_has_changed_since_is_refused(make_harness: Make) -> None:
    """Deleting from an old page would undo what was done since: here, the flag turned off for everyone."""
    h = world(make_harness)
    stored(h, percentage=50)
    loaded = revision(h)
    stored(h, everyone=False)
    kept = (rows(h), audit(h))
    refused = delete(h, replaces=loaded)
    assert (refused.status_code, refused.json()["code"]) == (409, "CONFLICT")
    assert (rows(h), audit(h)) == kept
    assert delete(h).status_code == 204
    assert rows(h) == []
    # Deleted already, by this operator or another: what was asked for is so.
    assert delete(h, replaces=loaded).status_code == 204


def test_each_change_gets_a_new_revision_that_the_answer_and_the_report_name(make_harness: Make) -> None:
    h = world(make_harness)
    first = put(h, everyone=True).json()["override"]["revision"]
    second = put(h, everyone=True).json()["override"]["revision"]
    assert first != second
    assert second == revision(h)
    [listed] = [f for f in h.client.get(RULES, headers=h.login(OPERATOR)).json()["flags"] if f["key"] == SHOWN.key]
    assert listed["override"]["revision"] == second


def test_targets_that_do_not_exist_are_stored_and_answered_like_those_that_do(make_harness: Make) -> None:
    """Nothing is looked up about an ID, so an answer says nothing about which users or organizations exist."""
    h = world(make_harness)
    real_user, real_org = user_id(h, "user_a"), org_id(h)
    nobody, nowhere = str(uuid4()), str(uuid4())
    exists = put(h, users=[real_user], organizations=[real_org])
    missing = put(h, users=[nobody], organizations=[nowhere])
    assert (exists.status_code, missing.status_code) == (200, 200)

    def without_ids(response: Any) -> Any:
        body = response.json()
        body["override"].update(
            users=len(body["override"]["users"]), organizations=len(body["override"]["organizations"])
        )
        body["override"].pop("changed_at")
        body["override"].pop("revision")
        return body

    assert without_ids(exists) == without_ids(missing)
    assert rows(h) == [("tests.shown", None, None, [nobody], [nowhere])]


def test_a_rule_is_kept_as_one_entry_each_and_a_rule_that_says_nothing_is_deleted(make_harness: Make) -> None:
    h = world(make_harness)
    person = str(uuid4())
    answered = put(h, percentage=25, users=[person, person])
    assert answered.json()["override"]["users"] == [person]
    assert rows(h) == [("tests.shown", None, 25, [person], [])]
    emptied = put(h)
    assert (emptied.status_code, emptied.json()["override"]) == (200, None)
    assert rows(h) == []


def test_the_report_lists_every_declared_flag_with_its_rule(make_harness: Make) -> None:
    h = world(make_harness)
    stored(h, HIDDEN.key, percentage=10)
    report = {flag["key"]: flag for flag in h.client.get(RULES, headers=h.login(OPERATOR)).json()["flags"]}
    assert {SHOWN.key, HIDDEN.key, "flags.preview"} <= report.keys()
    assert list(report) == sorted(report)
    hidden = report[HIDDEN.key]
    assert (hidden["declared"], hidden["description"], hidden["default"], hidden["browser_visible"]) == (
        True,
        HIDDEN.description,
        False,
        False,
    )
    assert (hidden["override"]["percentage"], hidden["override"]["everyone"]) == (10, None)
    assert report[SHOWN.key]["override"] is None


def test_a_rule_of_a_flag_declared_no_more_is_listed_says_nothing_to_anyone_and_can_be_deleted(
    make_harness: Make,
) -> None:
    h = world(make_harness)
    superuser_query(
        h.database_url,
        "INSERT INTO app.flag_overrides (key, everyone, changed_at) VALUES ('tests.removed', true, now()) "
        "RETURNING key",
    )
    a = h.login(OPERATOR)
    [removed] = [f for f in h.client.get(RULES, headers=a).json()["flags"] if f["key"] == "tests.removed"]
    assert (removed["declared"], removed["description"], removed["override"]["everyone"]) == (False, None, True)
    assert "tests.removed" not in h.client.get("/api/v1/flags", headers=h.login("user_a")).text
    assert put(h, "tests.removed", everyone=False).status_code == 404
    assert delete(h, "tests.removed", replaces=str(uuid4())).status_code == 409
    assert delete(h, "tests.removed").status_code == 204
    assert rows(h) == []
    assert delete(h, "tests.removed").status_code == 404


def test_an_operator_gets_404_for_a_flag_no_module_declares(make_harness: Make) -> None:
    h = world(make_harness)
    assert put(h, "tests.nobody", everyone=True).status_code == 404
    assert delete(h, "tests.nobody").status_code == 404
    assert (rows(h), audit(h)) == ([], [])


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"everyone": True},
        rule(percentage=101),
        rule(percentage=-1),
        rule(users=["not-a-uuid"]),
        rule(organizations=["org_acme"]),
        rule(users=[str(uuid4()) for _ in range(MAX_TARGETS + 1)]),
        rule(organizations=[str(uuid4()) for _ in range(MAX_TARGETS + 1)]),
        {**rule(), "sometimes": True},
        {key: value for key, value in rule(everyone=True).items() if key != "replaces"},
        rule(replaces="yesterday"),
    ],
)
def test_input_that_is_not_a_whole_rule_is_422_and_stores_nothing(make_harness: Make, body: dict[str, Any]) -> None:
    h = world(make_harness)
    response = h.client.put(f"{RULES}/tests.shown", json=body, headers=h.login(OPERATOR))
    assert (response.status_code, response.json()["code"]) == (422, "VALIDATION_FAILED")
    assert rows(h) == []


@pytest.mark.parametrize("key", ["Tests.shown", "tests", "tests.shown.more", "x" * 82])
def test_a_key_that_is_not_one_is_422_for_an_operator(make_harness: Make, key: str) -> None:
    h = world(make_harness)
    assert put(h, key).status_code == 422
    assert delete(h, key).status_code == 422


@pytest.mark.parametrize("query", ["", "?replaces=", "?replaces=yesterday"])
def test_a_deletion_that_names_no_revision_is_422_and_deletes_nothing(make_harness: Make, query: str) -> None:
    h = world(make_harness)
    stored(h, everyone=False)
    response = h.client.delete(f"{RULES}/tests.shown{query}", headers=h.login(OPERATOR))
    assert (response.status_code, response.json()["code"]) == (422, "VALIDATION_FAILED")
    assert [row[0] for row in rows(h)] == ["tests.shown"]


def test_a_rule_at_the_bounds_is_stored(make_harness: Make) -> None:
    h = world(make_harness)
    people = [str(uuid4()) for _ in range(MAX_TARGETS)]
    organizations = [str(uuid4()) for _ in range(MAX_TARGETS)]
    assert put(h, users=people, organizations=organizations).status_code == 200
    [(_, _, _, kept_users, kept_organizations)] = rows(h)
    assert (sorted(kept_users), sorted(kept_organizations)) == (sorted(people), sorted(organizations))


def test_a_deleted_user_is_taken_out_of_every_rule(make_harness: Make) -> None:
    h = world(make_harness, identity_webhook_verifier=ClerkWebhookVerifier(SVIX_SECRET))
    gone, stays = user_id(h, "user_a"), user_id(h, "user_b")
    stored(h, SHOWN.key, users=[gone])
    stored(h, HIDDEN.key, percentage=5, users=[gone, stays])
    before = {key: revision(h, key) for key in (SHOWN.key, HIDDEN.key)}
    assert clerk_send(h, "user.deleted", {"id": "user_a", "deleted": True}).json()["status"] == "processed"
    loaded = before[HIDDEN.key]
    h.container.kernel.outbox.drain()
    # The rule that named only them says nothing any more, so it is deleted.
    assert rows(h) == [("tests.hidden", None, 5, [stays], [])]
    # And a form loaded before cannot put them back.
    assert put(h, HIDDEN.key, percentage=5, users=[gone, stays], replaces=loaded).status_code == 409
