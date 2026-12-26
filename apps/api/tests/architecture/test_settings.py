"""Settings composition (ENV-02 to ENV-05): modules add settings without changing each other's.

``Settings`` inherits the kernel's and every module's settings class. A field name two of them
declare is not an error to pydantic: the first class in the MRO wins, with its default and its
bounds, and the other module's silently stops being enforced.

The request threads that each module's bounded external work may hold are declared the same way
(``<module>_reservations``, ADR-0003); the checks below hold those declarations to ``app/settings.py``.
"""

from __future__ import annotations

import ast
import inspect
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path

from pydantic import AliasChoices, BaseModel, Field

import app.modules
from app.kernel.infrastructure.reservations import Reservation
from app.settings import Settings, request_thread_reservations
from tests.conftest import make_settings

APP_DIR = Path(app.modules.__file__).parent.parent


def _declared(base: type[BaseModel]) -> set[str]:
    """The fields ``base`` declares itself, as opposed to inherits."""
    return {name for name in inspect.get_annotations(base) if name in base.model_fields}


def _names(base: type[BaseModel], field: str) -> set[str]:
    """The environment names a field reads: its own name, and its aliases."""
    alias = base.model_fields[field].validation_alias
    choices = list(alias.choices) if isinstance(alias, AliasChoices) else [alias]
    return {name.upper() for name in [field, *choices] if isinstance(name, str)}


def collisions(composed: type[BaseModel], package: str = "app.") -> dict[str, list[str]]:
    """Each environment name that more than one settings class (defined in ``package``) declares."""
    owners: dict[str, set[str]] = defaultdict(set)
    for base in composed.__mro__:
        if base is composed or not issubclass(base, BaseModel) or not base.__module__.startswith(package):
            continue
        for field in _declared(base):
            for name in _names(base, field):
                owners[name].add(f"{base.__name__}.{field}")
    return {name: sorted(found) for name, found in sorted(owners.items()) if len(found) > 1}


def test_the_application_composes_several_settings_classes() -> None:
    bases = {c.__name__ for c in Settings.__mro__ if c.__module__.startswith("app.")}
    assert {
        "CoreSettings",
        "IdentitySettings",
        "BillingSettings",  # pack:stripe
        "LLMSettings",  # pack:llm
        "WebSearchSettings",  # pack:websearch
        "RerankSettings",  # pack:rerank
        "ScholarSettings",  # pack:scholar
        "AssistantSettings",  # pack:assistant
        "NlpSettings",  # pack:nlp
        "OcrSettings",  # pack:ocr
        "DiagnosticsSettings",
    } <= bases


def test_no_two_settings_classes_read_the_same_environment_variable() -> None:
    assert collisions(Settings) == {}, "a setting is declared by one settings class only"


def test_the_check_finds_a_field_two_classes_declare() -> None:
    class First(BaseModel):
        shared_limit: int = 8

    class Second(BaseModel):
        shared_limit: int = 100

    class Other(BaseModel):
        other_limit: int = 1

    class Composed(First, Second, Other):
        pass

    assert collisions(Composed, package="tests.") == {"SHARED_LIMIT": ["First.shared_limit", "Second.shared_limit"]}


def test_the_check_finds_an_alias_two_fields_read() -> None:
    class First(BaseModel):
        first_key: str | None = Field(default=None, validation_alias=AliasChoices("SECOND_KEY"))

    class Second(BaseModel):
        second_key: str | None = None

    class Composed(First, Second):
        pass

    assert collisions(Composed, package="tests.") == {"SECOND_KEY": ["First.first_key", "Second.second_key"]}


def _calls(tree: ast.AST, suffix: str) -> set[str]:
    """The functions whose names end in ``suffix`` that ``tree`` calls by name."""
    return {
        node.func.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id.endswith(suffix)
    }


def _entry_points(source: str, suffix: str) -> set[str]:
    """The functions ending in ``suffix`` that a settings file defines and none of its own functions calls."""
    tree = ast.parse(source)
    defined = {n.name for n in tree.body if isinstance(n, ast.FunctionDef) and n.name.endswith(suffix)}
    # A helper that another function of the file calls is not an entry point.
    return defined - _calls(tree, suffix)


def uncalled(suffix: str, app_settings: str, module_settings: dict[str, str]) -> dict[str, list[str]]:
    """Each module's entry points ending in ``suffix`` that ``app/settings.py`` never calls (all as source text)."""
    run_by_settings = _calls(ast.parse(app_settings), suffix)
    missing = {
        module: sorted(_entry_points(text, suffix) - run_by_settings) for module, text in module_settings.items()
    }
    return {module: names for module, names in missing.items() if names}


def _module_settings() -> dict[str, str]:
    return {path.parent.name: path.read_text() for path in sorted((APP_DIR / "modules").glob("*/settings.py"))}


def test_every_modules_problems_function_runs_when_settings_load() -> None:
    """A ``*_problems`` function that ``Settings._validate`` does not call validates nothing."""
    modules = _module_settings()
    assert any(_entry_points(text, "_problems") for text in modules.values()), (
        "expected module settings with a problems function"
    )
    missing = uncalled("_problems", (APP_DIR / "settings.py").read_text(), modules)
    assert missing == {}, "add each to Settings._validate in app/settings.py"


def test_every_modules_reservations_function_is_called_by_settings() -> None:
    """A ``*_reservations`` function that ``app/settings.py`` does not call declares nothing: its threads go uncounted."""
    modules = _module_settings()
    assert any(_entry_points(text, "_reservations") for text in modules.values()), (
        "expected module settings with a reservations function"
    )
    missing = uncalled("_reservations", (APP_DIR / "settings.py").read_text(), modules)
    assert missing == {}, "add each to request_thread_reservations in app/settings.py"


def test_the_check_finds_a_function_that_app_settings_never_calls() -> None:
    modules = {
        "notes": "def notes_problems(s, core): ...\ndef notes_reservations(s): ...",
        # A helper that another function of the file calls is not an entry point.
        "mail": "def mail_reservations(s): return _sends_reservations(s)\ndef _sends_reservations(s): ...",
    }
    calls_mail_only = "def sums(s): return mail_reservations(s)"
    assert uncalled("_reservations", calls_mail_only, modules) == {"notes": ["notes_reservations"]}
    assert uncalled("_problems", calls_mail_only, modules) == {"notes": ["notes_problems"]}

    # A call anywhere in app/settings.py counts.
    calls_both = calls_mail_only + "\ndef validate(s, core): return notes_problems(s, core), notes_reservations(s)"
    assert uncalled("_reservations", calls_both, modules) == {}
    assert uncalled("_problems", calls_both, modules) == {}


def undeclared_bounds(fields: Iterable[str], reservations: Iterable[Reservation]) -> list[str]:
    """The ``*_max_concurrent_*`` settings among ``fields`` that no reservation names, as environment variables."""
    declared = {r.setting for r in reservations}
    return sorted(name.upper() for name in fields if "_max_concurrent_" in name and name.upper() not in declared)


def test_every_concurrency_bound_is_declared_as_a_reservation() -> None:
    """A ``*_max_concurrent_*`` setting caps work that may hold a request thread until a provider answers.

    A bound that no reservation names leaves those threads out of the budget that keeps scoped requests
    from waiting for a thread of their own.
    """
    assert [name for name in Settings.model_fields if "_max_concurrent_" in name], "expected concurrency bounds"
    undeclared = undeclared_bounds(Settings.model_fields, request_thread_reservations(make_settings()))
    assert undeclared == [], "declare each in its module's <module>_reservations (with 0 threads if it holds none)"


def test_the_check_finds_a_concurrency_bound_that_no_reservation_names() -> None:
    fields = ["reports_max_concurrent_exports", "notes_max_concurrent_calls", "database_pool_max_size"]
    declared = [Reservation("REPORTS_MAX_CONCURRENT_EXPORTS", 4, "exports"), Reservation(None, 5, "key-set lookups")]

    assert undeclared_bounds(fields, declared) == ["NOTES_MAX_CONCURRENT_CALLS"]
    assert undeclared_bounds(fields, [*declared, Reservation("NOTES_MAX_CONCURRENT_CALLS", 0, "none counted")]) == []
