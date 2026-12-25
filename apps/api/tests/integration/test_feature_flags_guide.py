"""The examples of docs/features/feature-flags.md, run as they stand: what the page tells a reader to copy is held to
the code. Its ``tsx`` block is run by ``apps/web/src/features/feature-flags/guide.test.tsx``.

The four blocks are ```` ```python <label> ```` and ```` ```bash <label> ````; the flag of the first is declared here
by the projects module, as the guide says, and the other blocks import it from the module's ``domain.py``.
"""

from __future__ import annotations

import json
import re
import shlex
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi import APIRouter, Depends

from app import bootstrap, cli
from app.kernel.feature_flags import FlagDeclarations
from app.kernel.http.app import API_PREFIX
from app.kernel.infrastructure import migrations
from app.kernel.infrastructure.config import DatabaseSettings
from app.kernel.tenancy import ContextKind, TenantContext
from app.modules.projects import domain as projects_domain
from tests.conftest import Harness, make_settings, superuser_query
from tests.integration.test_platform import authorization_problems

pytestmark = pytest.mark.db

GUIDE = Path(__file__).resolve().parents[4] / "docs" / "features" / "feature-flags.md"
ALICE = "00000000-0000-4000-8000-00000000a11c"  # seeded: admin of the organization org_seedAcme
PREVIEW_ROUTE = f"{API_PREFIX}/projects-preview"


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
    """The flags the projects module declares: those of the guide's first block. A test empties the list to take the
    declaration out, as the guide's removal does."""
    first = shown("declare")
    flags = list(first["contribution"].feature_flags)
    build_projects = bootstrap.build_projects

    def with_them(*args: Any) -> Any:
        module = build_projects(*args)
        module.contribution.feature_flags += flags
        return module

    monkeypatch.setattr(bootstrap, "build_projects", with_them)
    # The first block puts PREVIEW in the module's domain.py, from where the other blocks import it.
    monkeypatch.setattr(projects_domain, "PREVIEW", first["PREVIEW"], raising=False)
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


def test_the_route_of_the_guide_is_closed_while_the_flag_is_off(h: Harness) -> None:
    router = shown("route")["preview_router"](h.container.identity.auth, h.container.kernel)
    h.client.app.include_router(router, prefix=API_PREFIX)  # type: ignore[attr-defined]
    headers = h.login("user_a")

    missing = h.client.get(f"{API_PREFIX}/no-such-path", headers=headers).json()
    closed = h.client.get(PREVIEW_ROUTE, headers=headers)
    assert (closed.status_code, closed.json()["detail"]) == (404, missing["detail"])
    assert h.client.get(PREVIEW_ROUTE).status_code == 401
    assert [problem for problem in authorization_problems(h.client.app) if "projects-preview" in problem] == []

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
