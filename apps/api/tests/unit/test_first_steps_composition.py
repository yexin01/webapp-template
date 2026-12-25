"""Startup and the first steps the modules declare (STEP-01): a key declared twice, a key that is not the module's, a
thirteenth step, a page that is no path of this application and a permission no module registers each stop it, with
what was opened closed. A built application asks the steps in the order its modules were composed."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from app import bootstrap
from app.bootstrap import build_container
from app.kernel.authorization import ALL_ROLES, Permission
from app.kernel.first_steps import MAX_STEPS, FirstStep
from app.modules.projects.domain import PROJECT_READ
from app.modules.projects.service import ProjectService
from tests.conftest import make_settings

WEB_PAGES = Path(__file__).resolve().parents[4] / "apps" / "web" / "src" / "app"


def step(key: str, permission: Permission = PROJECT_READ) -> FirstStep:
    return FirstStep(key, key, f"About {key}.", "/dashboard", permission, lambda ctx: False)


def also_declare(monkeypatch: pytest.MonkeyPatch, builder: str, *declared: FirstStep) -> list[str]:
    """``bootstrap.<builder>`` returns a module that declares more steps. The list names the builder once its module
    is closed."""
    build = getattr(bootstrap, builder)
    closed: list[str] = []

    def build_and_declare(*args: Any, **kwargs: Any) -> Any:
        module = build(*args, **kwargs)
        module.contribution.first_steps.extend(declared)
        module.contribution.closers.append(lambda: closed.append(builder))
        return module

    monkeypatch.setattr(bootstrap, builder, build_and_declare)
    return closed


def keys(**settings: Any) -> list[str]:
    container = build_container(make_settings(**settings))
    try:
        return [declared.key for declared in container.first_steps.steps.all()]
    finally:
        container.close()


@pytest.mark.parametrize(
    ("declared", "refusal"),
    [
        ([step("projects.share"), step("projects.share")], "first step 'projects.share' is declared twice"),
        ([step("profile.add")], "'profile.add' of module 'projects' does not begin with 'projects.'"),
    ],
    ids=["twice", "not-the-modules-name"],
)
def test_a_key_that_breaks_a_rule_stops_startup_and_closes_what_was_opened(
    monkeypatch: pytest.MonkeyPatch, declared: list[FirstStep], refusal: str
) -> None:
    closed = also_declare(monkeypatch, "build_projects", *declared)

    with pytest.raises(ValueError, match=refusal.replace(".", r"\.")):
        build_container(make_settings())
    assert closed == ["build_projects"]


def test_twelve_steps_start_and_a_thirteenth_stops_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    spare = MAX_STEPS - len(keys())
    also_declare(monkeypatch, "build_identity", *[step(f"identity.step_{n}") for n in range(spare)])
    assert len(keys()) == MAX_STEPS

    closed = also_declare(monkeypatch, "build_projects", step("projects.one_more"))
    with pytest.raises(ValueError, match="at most 12 first steps"):
        build_container(make_settings())
    assert closed == ["build_projects"]


def test_a_step_whose_permission_no_module_registers_stops_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    """TEN-02: the permission a step needs is one a module's ``domain.py`` defines, with its grants."""
    made_up = Permission("things:share", personal=True, org_roles=ALL_ROLES)
    closed = also_declare(monkeypatch, "build_projects", step("projects.share", made_up))

    with pytest.raises(ValueError, match=r"first step 'projects\.share' declares things:share"):
        build_container(make_settings())
    assert closed == ["build_projects"]


def test_a_step_whose_page_is_no_path_of_this_application_stops_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    """SEC-14: the page is checked where the step is declared, before any request."""

    def elsewhere(self: ProjectService) -> FirstStep:
        return FirstStep("projects.create", "t", "d", "//example.com/projects", PROJECT_READ, lambda ctx: False)

    monkeypatch.setattr(ProjectService, "first_step", elsewhere)

    with pytest.raises(ValueError, match=r"the path of 'projects\.create' is not a path of this application"):
        build_container(make_settings())


def test_a_built_application_lists_the_shipped_steps_in_the_order_its_modules_were_composed() -> None:
    """A module made by ``pnpm new:module`` adds its step where it is composed; the ones named here keep their order
    around it. Each is registered under its module's name, one built from other modules' services included."""
    shipped = [
        "files.upload",  # pack:files
        "projects.create",
        "rag.add_document",  # pack:rag
        "assistant.ask",  # pack:assistant
    ]

    assert [key for key in keys() if key in shipped] == shipped


def test_every_shipped_step_is_taken_on_a_page_of_the_web_app() -> None:
    container = build_container(make_settings())
    try:
        for declared in container.first_steps.steps.all():
            page = WEB_PAGES / declared.path.split("?")[0].split("#")[0].strip("/") / "page.tsx"
            assert page.is_file(), f"{declared.key}: no page at {declared.path}"
    finally:
        container.close()


# pack:files:start
def test_without_a_file_store_no_file_is_asked_for() -> None:
    """A step is declared only while its module can do what it asks."""
    assert "files.upload" in keys()
    assert "files.upload" not in keys(files_mode="disabled")


# pack:files:end
# pack:rag:start
def test_without_an_embedding_model_no_document_is_asked_for() -> None:
    assert "rag.add_document" in keys()
    assert "rag.add_document" not in keys(llm_mode="disabled")


# pack:rag:end
# pack:assistant:start
def test_without_a_model_no_conversation_is_asked_for() -> None:
    assert "assistant.ask" in keys()
    assert "assistant.ask" not in keys(llm_mode="disabled")


# pack:assistant:end
