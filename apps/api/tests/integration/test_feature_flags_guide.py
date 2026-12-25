"""The examples of docs/features/feature-flags.md, run as they stand: what the page tells a reader to copy is held to
the code. Its ``tsx`` block is run by ``apps/web/src/features/feature-flags/guide.test.tsx``.

The blocks are fenced ```` ```python <label> ```` and ```` ```bash <label> ````. The flag of the first two is declared
here by the projects module, as the guide says, and the other blocks import it from the module's ``domain.py``; each is
also held to the layer rules of the file it goes into, and the route to the rules of every operation.
"""

from __future__ import annotations

import ast
import json
import re
import shlex
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import grimp
import pytest
from fastapi import APIRouter, Depends

from app import bootstrap, cli
from app.kernel.feature_flags import FlagDeclarations
from app.kernel.http.app import API_PREFIX
from app.kernel.infrastructure import migrations
from app.kernel.infrastructure.config import DatabaseSettings
from app.kernel.tenancy import ContextKind, Role, TenantContext
from app.modules.identity.ports import ExternalMembership
from app.modules.projects import domain as projects_domain
from tests.architecture.test_layer_imports import part_violations, violations
from tests.conftest import Harness, make_settings, superuser_query
from tests.integration.test_document_metadata import operation_id_problems
from tests.integration.test_platform import authorization_problems

pytestmark = pytest.mark.db

GUIDE = Path(__file__).resolve().parents[4] / "docs" / "features" / "feature-flags.md"
ALICE = "00000000-0000-4000-8000-00000000a11c"  # seeded: admin of the organization org_seedAcme
PREVIEW_ROUTE = f"{API_PREFIX}/projects-preview"
# The file of the projects module that each Python block of the guide goes into: what it imports must be allowed there.
PLACED = {"domain": "domain", "module": "module", "service": "service", "route": "routes", "job": "service"}


def block(info: str) -> str:
    """The one block fenced ```` ```<info> ```` of the guide."""
    found = re.findall(rf"^```{info}\n(.*?)^```$", GUIDE.read_text(encoding="utf-8"), re.M | re.S)
    assert len(found) == 1, f"the guide has {len(found)} blocks ```{info}"
    return str(found[0])


def shown(label: str) -> dict[str, Any]:
    """What the one block ```` ```python <label> ```` defines, run as it stands: as a module of its own, without this
    file's ``from __future__ import annotations``."""
    namespace: dict[str, Any] = {"__name__": f"{label}_of_the_guide"}
    code = compile(block(f"python {label}"), "docs/features/feature-flags.md", "exec", dont_inherit=True)
    exec(code, namespace)  # noqa: S102 - our own document
    return namespace


@pytest.fixture
def declared(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """The flags the projects module declares: those of the guide's first two blocks. A test empties the list to take the
    declaration out, as the guide's removal does."""
    # The first block puts PREVIEW in the module's domain.py, from where the other blocks import it.
    monkeypatch.setattr(projects_domain, "PREVIEW", shown("domain")["PREVIEW"], raising=False)
    flags = list(shown("module")["contribution"].feature_flags)
    build_projects = bootstrap.build_projects

    def with_them(*args: Any) -> Any:
        module = build_projects(*args)
        module.contribution.feature_flags += flags
        return module

    monkeypatch.setattr(bootstrap, "build_projects", with_them)
    return flags


@pytest.fixture
def h(declared: list[Any], make_harness: Callable[..., Harness]) -> Harness:
    return make_harness()


def person(h: Harness, user: str = "user_a") -> TenantContext:
    """The context of a person who has signed in once."""
    response = h.client.get(f"{API_PREFIX}/me", headers=h.login(user))
    assert response.status_code == 200, response.text
    return TenantContext(uuid.UUID(response.json()["user_id"]), user, ContextKind.PERSONAL)


def turn(h: Harness, on: bool, **subject: Any) -> None:
    h.container.feature_flags.service.set_rule("projects.preview", on=on, **subject)


def imported(source: str) -> list[str]:
    """The modules a block imports, as the layer check reads a file."""
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            found.append(node.module or "")
    return found


def test_each_block_imports_only_what_the_file_it_goes_into_may() -> None:
    """The layer rules of tests/architecture, as if each block were pasted into its file of the projects module."""
    labels = re.findall(r"^```python (\w+)$", GUIDE.read_text(encoding="utf-8"), re.M)
    assert sorted(labels) == sorted(PLACED), "say in PLACED where each block goes"
    graph = grimp.ImportGraph()
    for label, layer in PLACED.items():
        for name in imported(block(f"python {label}")):
            graph.add_import(importer=f"app.modules.projects.{layer}", imported=name)
    assert violations(graph) + part_violations(graph) == []


def test_the_flag_of_the_guide_is_declared_as_the_guide_says(declared: list[Any]) -> None:
    [flag] = declared
    assert (flag.key, flag.default, flag.public) == ("projects.preview", False, True)
    FlagDeclarations().register("projects", declared)  # the projects module may declare it
    with pytest.raises(ValueError, match="feature flag"):
        FlagDeclarations().register("reports", declared)  # and no other may


def test_the_service_of_the_guide_answers_for_the_caller(h: Harness) -> None:
    sections = shown("service")["Sections"](h.container.kernel.flags)
    mine, theirs = person(h), person(h, "user_b")
    assert sections.of(mine) == ["projects"]

    turn(h, on=True, user=str(mine.user_id))

    assert sections.of(mine) == ["projects", "next week"]
    assert sections.of(theirs) == ["projects"]


def test_a_first_question_asked_inside_a_transaction_of_ones_own_fails_in_a_route(h: Harness) -> None:
    """What the guide says under "Ask for it in a service": ask before opening a transaction of your own."""
    auth, kernel = h.container.identity.auth, h.container.kernel
    flag = projects_domain.PREVIEW  # type: ignore[attr-defined]  # put there by the fixture
    own = kernel.transactions(lambda conn: conn)
    router = APIRouter(dependencies=[Depends(auth.authenticate), Depends(kernel.request_transaction, scope="function")])

    @router.get("/asks-first")
    def asks_first(ctx: TenantContext = Depends(auth.personal)) -> bool:  # noqa: B008 - a probe of the test
        answer = kernel.flags.enabled(ctx, flag)
        with own.as_tenant(ctx):
            return answer

    @router.get("/asks-inside")
    def asks_inside(ctx: TenantContext = Depends(auth.personal)) -> bool:  # noqa: B008 - a probe of the test
        with own.as_tenant(ctx):
            return kernel.flags.enabled(ctx, flag)

    h.client.app.include_router(router, prefix=API_PREFIX)  # type: ignore[attr-defined]
    headers = h.login("user_a")

    assert h.client.get(f"{API_PREFIX}/asks-first", headers=headers).status_code == 200
    assert h.client.get(f"{API_PREFIX}/asks-inside", headers=headers).status_code == 500


def test_the_handler_of_the_guide_asks_for_the_user_and_the_organization_of_the_work(h: Harness) -> None:
    """What the guide says under "Ask from a job or an event handler": the organization's rule acts for its work."""
    h.directory.set("user_a", [ExternalMembership("org_a", Role.MEMBER)])
    flags, flag = h.container.kernel.flags, projects_domain.PREVIEW  # type: ignore[attr-defined]
    boards = shown("job")["Boards"](flags)
    h.container.kernel.handlers.subscribe(projects_domain.ProjectCreated, "guide.boards", boards.project_created)
    headers = h.login("user_a")

    def created() -> tuple[uuid.UUID, uuid.UUID]:
        """A project of the organization and one of the person's own: their IDs."""
        ids = []
        for path in ("/orgs/org_a/projects", "/projects"):
            response = h.client.post(f"{API_PREFIX}{path}", headers=headers, json={"name": "A project"})
            assert response.status_code == 201, response.text
            ids.append(uuid.UUID(response.json()["id"]))
        return ids[0], ids[1]

    created()
    assert boards.made == []

    turn(h, on=True, organization="org_a")
    in_acme, _ = created()
    assert boards.made == [in_acme]

    turn(h, on=True)  # everyone, and the organization switched off
    turn(h, on=False, organization="org_a")
    _, alone = created()
    assert boards.made == [in_acme, alone]

    # The answer comes from the two IDs alone: someone who has left the organization changes nothing for its work.
    [(user_id, org_id)] = superuser_query(h.database_url, "SELECT user_id, org_id FROM app.organization_memberships")
    superuser_query(h.database_url, "DELETE FROM app.organization_memberships")
    assert flags.enabled_for(flag, user_id=user_id, org_id=org_id) is False
    assert flags.enabled_for(flag, user_id=user_id, org_id=None) is True


def test_the_route_of_the_guide_is_closed_while_the_flag_is_off(h: Harness) -> None:
    kernel = h.container.kernel
    router = shown("route")["preview_router"](h.container.identity.auth, kernel.request_transaction, kernel.flags)
    h.client.app.include_router(router, prefix=API_PREFIX)  # type: ignore[attr-defined]
    headers = h.login("user_a")

    missing = h.client.get(f"{API_PREFIX}/no-such-path", headers=headers).json()
    closed = h.client.get(PREVIEW_ROUTE, headers=headers)
    assert (closed.status_code, closed.json()["detail"]) == (404, missing["detail"])
    assert h.client.get(PREVIEW_ROUTE).status_code == 401
    assert [problem for problem in authorization_problems(h.client.app) if "projects-preview" in problem] == []
    app = h.client.app
    app.openapi_schema = None  # type: ignore[attr-defined]  # built anew, with the route
    assert [problem for problem in operation_id_problems(app) if "projects-preview" in problem] == []
    operation = app.openapi()["paths"][PREVIEW_ROUTE]["get"]  # type: ignore[attr-defined]
    assert operation["summary"].strip()
    assert operation.get("description", "").strip()

    turn(h, on=True)

    opened = h.client.get(PREVIEW_ROUTE, headers=headers)
    assert (opened.status_code, opened.json()) == (200, {"next_week": "A board for your projects."})


def test_the_answer_over_http_that_the_guide_shows_is_the_one_sent(h: Harness) -> None:
    turn(h, on=True, user=str(person(h).user_id))

    response = h.client.get(f"{API_PREFIX}/feature-flags", headers=h.login("user_a"))

    assert (response.status_code, response.json()) == (200, json.loads(block("json")))


# -- The commands: the rollout and the removal -----------------------------------------------------------------------


@pytest.fixture
def seeded(db: str, declared: list[Any], monkeypatch: pytest.MonkeyPatch) -> str:
    """The command's environment: the seeded test database as ``DATABASE_URL``, and the application it builds."""
    migrations.seed(db)
    monkeypatch.setitem(DatabaseSettings.model_config, "env_file", None)  # never a .env on this machine
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("DATABASE_URL", db)
    monkeypatch.setattr(bootstrap, "bootstrap", lambda: bootstrap.build_container(make_settings(database_url=db)))
    return db


def commands(label: str) -> list[list[str]]:
    """The arguments of each ``python -m app.cli flags`` line of a block, with the two IDs filled in."""
    values = {"$USER_ID": ALICE, "$ORG_ID": "org_seedAcme"}
    start = "uv run python -m app.cli flags "
    lines = [line for line in block(f"bash {label}").splitlines() if line.startswith(start)]
    assert lines
    return [[values.get(a, a) for a in shlex.split(line.removeprefix(start), comments=True)] for line in lines]


def told(capsys: pytest.CaptureFixture[str], argv: list[str]) -> list[str]:
    status = cli.main(["flags", *argv])
    out, err = capsys.readouterr()
    assert (status, err) == (0, ""), (argv, status, out, err)
    return out.splitlines()


def rules(url: str) -> list[tuple[Any, ...]]:
    return superuser_query(
        url,
        "SELECT CASE WHEN org_id IS NOT NULL THEN 'organization' WHEN user_id IS NOT NULL THEN 'user' "
        "ELSE 'everyone' END, enabled, share FROM app.feature_flag_rules ORDER BY 1",
    )


def test_the_commands_of_the_guide_roll_the_flag_out_and_then_remove_it(
    seeded: str, declared: list[Any], capsys: pytest.CaptureFixture[str]
) -> None:
    listed, *changes = commands("rollout")
    assert listed == ["list"]
    assert any(line.startswith("projects.preview  flag  default=off  public=yes") for line in told(capsys, listed))

    said = [told(capsys, argv) for argv in changes]

    organization = "organization=org_seedAcme"
    assert said == [
        [f"projects.preview  user={ALICE}  none -> on"],
        [f"projects.preview  {organization}  none -> on"],
        ["projects.preview  everyone  none -> on percent=10"],
        ["projects.preview  everyone  on percent=10 -> on percent=50"],
        ["projects.preview  everyone  on percent=50 -> on percent=100"],
    ]
    assert rules(seeded) == [("everyone", True, 100), ("organization", True, None), ("user", True, None)]

    declared.clear()  # the second step of the removal: no module declares the flag now

    listed, *cleared = commands("removal")
    assert listed == ["list"]
    assert "projects.preview  undeclared  its rules are ignored" in told(capsys, listed)

    for argv in cleared:
        [line] = told(capsys, argv)
        assert line.endswith("-> none"), line
    assert rules(seeded) == []
