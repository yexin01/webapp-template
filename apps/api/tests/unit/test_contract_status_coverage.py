"""The reverse contract check (API-08): at the end of a full run, every (operation, status) pair that
packages/contracts/openapi.json declares was answered by a response of some test, apart from the pairs
``STATUS_EXEMPTIONS`` (tests/openapi_contract.py) lists, each with its reason.

A run of part of the suite says nothing about the pairs it did not exercise, so the check runs only on a full run whose
tests all passed, and the summary says whether it ran, and why not. ``pnpm test:api``, verify's api-tests step (CI's
API job runs verify: tests/unit/test_ci_workflows.py) and the whole-suite run of ``pnpm test:new-module`` are full runs:
the last test here keeps them so.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import tests.conftest as shared
from tests.api_surface import SURFACE
from tests.openapi_contract import Contract, Record

API_DIR = Path(__file__).resolve().parents[2]
REPO = API_DIR.parents[1]

# -- Which pairs a response answers, and which declared pairs nothing answered --------------------------------------

THINGS: dict[str, Any] = {
    "openapi": "3.1.0",
    "paths": {
        "/api/v1/things": {"post": {"responses": {"201": {}, "default": {}}}},
        "/api/v1/things/{thing_id}": {"get": {"responses": {"200": {}, "404": {}, "4XX": {}}}},
        "/api/v1/things/mine": {"get": {"responses": {"200": {}}}},
    },
}


def response(method: str, path: str, status: int) -> Record:
    return Record(method, path, status, "", b"")


def test_a_response_answers_the_declared_entry_it_is_checked_against() -> None:
    """Its own status, else its status class, else ``default``: the entry conformance checks it against. A response of
    no operation, or of a status its operation does not declare (the platform's 413 and 500), answers nothing."""
    answered = Contract(THINGS).answered(
        [
            response("GET", "/api/v1/things/7", 200),
            response("GET", "/api/v1/things/7", 409),
            response("GET", "/api/v1/things/mine", 200),  # the most literal template
            response("POST", "/api/v1/things", 503),
            response("GET", "/api/v1/things/7", 500),
            response("DELETE", "/api/v1/things/7", 204),
            response("GET", "/api/v1/elsewhere", 200),
        ]
    )
    assert answered == {
        ("GET", "/api/v1/things/{thing_id}", "200"),
        ("GET", "/api/v1/things/{thing_id}", "4XX"),
        ("GET", "/api/v1/things/mine", "200"),
        ("POST", "/api/v1/things", "default"),
    }


def test_the_check_names_each_declared_pair_nothing_answered_and_each_exemption_that_no_longer_applies() -> None:
    contract = Contract(THINGS)
    assert len(contract.declared()) == 6
    answered = {
        ("GET", "/api/v1/things/{thing_id}", "200"),
        ("GET", "/api/v1/things/{thing_id}", "4XX"),
        ("GET", "/api/v1/things/mine", "200"),
        ("POST", "/api/v1/things", "default"),
    }
    exemptions = {
        ("POST", "/api/v1/things", "201"): "only a job creates one",
        ("GET", "/api/v1/things/{thing_id}", "200"): "was untested",
        ("GET", "/api/v1/gone", "200"): "the route was removed",
    }
    unanswered, stale = contract.coverage(answered, exemptions)
    assert unanswered == ["GET /api/v1/things/{thing_id} -> 404"]
    assert stale == [
        "GET /api/v1/gone -> 200: not declared (the route was removed)",
        "GET /api/v1/things/{thing_id} -> 200: answered (was untested)",
    ]
    assert contract.coverage(contract.declared(), {}) == ([], [])


@pytest.mark.parametrize("reason", ["", "  \n"], ids=["empty", "blank"])
def test_an_exemption_without_its_reason_exempts_nothing_and_is_named(reason: str) -> None:
    """Each exemption says why no test answers its pair: one that does not exempts nothing."""
    contract = Contract(THINGS)
    missing = ("GET", "/api/v1/things/{thing_id}", "404")
    unanswered, stale = contract.coverage(contract.declared() - {missing}, {missing: reason})
    assert unanswered == ["GET /api/v1/things/{thing_id} -> 404"]
    assert stale == ["GET /api/v1/things/{thing_id} -> 404: no reason given"]


def test_the_committed_document_declares_pairs_for_the_check_to_compare() -> None:
    """121 pairs when the check was written; a document that declared none would pass it without a test. The floor is
    the app's count less the margin it had in the complete template (tests/api_surface.py)."""
    assert len(Contract().declared()) >= SURFACE["pairs"] - 28  # a floor: tests/api_surface.py


# -- When a run is the full suite ------------------------------------------------------------------------------------


def configured(*args: str, invocation: Path = API_DIR, testpaths: tuple[str, ...] = ("tests",), **options: Any) -> Any:
    """What the check reads of a run's configuration: the paths pytest collects (none given: the configured test paths,
    as pytest passes them when it is started where pyproject.toml is), where it was started, and the options set."""
    return SimpleNamespace(
        args=list(args) or list(testpaths),
        invocation_params=SimpleNamespace(dir=invocation),
        rootpath=API_DIR,
        getini=lambda name: list(testpaths) if name == "testpaths" else None,
        option=SimpleNamespace(**options),
        stash=pytest.Stash(),
    )


@pytest.mark.parametrize(
    "config",
    [
        configured(),
        configured("tests"),
        configured("tests/"),
        configured(str(API_DIR / "tests"), invocation=API_DIR / "tests" / "unit"),
        configured("apps/api/tests", invocation=REPO),
        configured("tests", testpaths=("tes*",)),  # pytest expands the configured paths
        configured(keyword="", markexpr="", deselect=None, ignore=None, lf=False, collectonly=False),  # the defaults
        configured(inifilename=None, rootdir=None, override_ini=None),
        # The suite's addopts has --strict-markers, which pytest records as an override of strict_markers.
        configured(override_ini=["strict_markers=true", "cache_dir=elsewhere"]),
    ],
    ids=[
        "no path",
        "tests",
        "tests/",
        "absolute",
        "from the repository",
        "a pattern",
        "default options",
        "no configuration replaced",
        "overrides that decide nothing collected",
    ],
)
def test_a_run_of_the_configured_test_paths_with_nothing_narrowing_them_is_the_full_suite(config: Any) -> None:
    assert shared.narrowed_selection(config) is None


PATHS = "paths other than the configured testpaths"
# The settings that decide which tests the configured paths hold: one overridden (-o, or -o in PYTEST_ADDOPTS) makes
# the run collect what the suite's configuration does not say, even when its paths are the configured ones.
COLLECTION_SETTINGS = (
    "testpaths",
    "python_files",
    "python_classes",
    "python_functions",
    "norecursedirs",
    "collect_imported_tests",
)


@pytest.mark.parametrize(
    ("config", "reason"),
    [
        *[
            (configured(override_ini=["strict_markers=true", f"{name}=x"]), f"-o {name}")
            for name in COLLECTION_SETTINGS
        ],
        # Another configuration file, even the suite's own named again, or another root for the configured paths:
        # what the whole suite is cannot be told.
        (configured(inifilename="other.ini"), "-c"),
        (configured(rootdir=str(API_DIR / "tests")), "--rootdir"),
    ],
    ids=[*[f"-o {name}" for name in COLLECTION_SETTINGS], "-c", "--rootdir"],
)
def test_a_run_whose_configuration_of_the_suite_was_replaced_is_part_of_the_suite(config: Any, reason: str) -> None:
    """Its paths are the configured test paths, but the configuration that says what they hold is not the suite's."""
    assert shared.narrowed_selection(config) == reason


@pytest.mark.parametrize(
    ("config", "reason"),
    [
        (configured("tests/unit"), PATHS),
        (configured("tests/unit/test_errors.py::test_x"), PATHS),
        (configured("tests", "tests/unit/test_errors.py"), PATHS),
        # Started in a directory of the suite with no path: pytest collects that directory.
        (configured(str(API_DIR / "tests" / "unit"), invocation=API_DIR / "tests" / "unit"), PATHS),
        # No configured test paths: what the whole suite is cannot be told.
        (configured("tests", testpaths=()), PATHS),
        (configured(keyword="contract"), "-k"),
        (configured(markexpr="db"), "-m"),
        (configured(deselect=["tests/unit/test_errors.py::test_x"]), "--deselect"),
        (configured(ignore=["tests/unit"]), "--ignore"),
        (configured(ignore_glob=["*sandbox*"]), "--ignore-glob"),
        (configured(lf=True), "--last-failed"),
        (configured(stepwise=True), "--stepwise"),
        (configured(collectonly=True), "--collect-only"),
        (configured(setuponly=True), "--setup-only"),
        (configured(showfixtures=True), "--fixtures"),
    ],
    ids=[
        "a directory of the suite",
        "one test",
        "the suite and a file of it",
        "started in a directory of the suite",
        "no configured test paths",
        "-k",
        "-m",
        "--deselect",
        "--ignore",
        "--ignore-glob",
        "--last-failed",
        "--stepwise",
        "--collect-only",
        "--setup-only",
        "--fixtures",
    ],
)
def test_a_run_that_names_other_paths_or_narrows_them_is_part_of_the_suite(config: Any, reason: str) -> None:
    assert shared.narrowed_selection(config) == reason


def finished(config: Any, exitstatus: int = pytest.ExitCode.OK) -> Any:
    """The session a run of ``config`` ends with, after the hooks that record its selection ran."""
    shared.pytest_configure(config)
    return SimpleNamespace(config=config, exitstatus=exitstatus)


def deselect(config: Any, count: int) -> None:
    shared.pytest_deselected([SimpleNamespace(config=config) for _ in range(count)])


def test_the_check_runs_on_a_full_run_whose_tests_all_passed_and_names_what_nothing_answered() -> None:
    declared = Contract().declared()
    answerable = declared - shared.STATUS_EXEMPTIONS.keys()
    missing = min(answerable)
    coverage = shared._status_coverage(finished(configured()), answerable - {missing}, [])
    assert coverage == shared.StatusCoverage(len(declared), (f"{missing[0]} {missing[1]} -> {missing[2]}",), ())
    assert shared._status_coverage(finished(configured()), answerable, []) == shared.StatusCoverage(len(declared))


@pytest.mark.parametrize(
    ("deselected", "reason"), [(1, "1 test was deselected"), (3, "3 tests were deselected")], ids=["one", "three"]
)
def test_a_run_from_which_tests_were_deselected_is_not_judged(deselected: int, reason: str) -> None:
    """By an option, or by a plugin that deselects without one: what they would have answered is unknown."""
    config = configured()
    session = finished(config)
    deselect(config, deselected)
    assert shared._status_coverage(session, set(), []) == shared.StatusCoverage(skipped=reason)


def test_a_run_that_is_not_judged_says_why() -> None:
    narrowed = finished(configured(markexpr="db"))
    assert shared._status_coverage(narrowed, set(), []).skipped == "the run selected part of the suite (-m)"
    without_database = finished(configured())
    without_database.config.stash[shared.DATABASE_SKIPPED] = True
    assert shared._status_coverage(without_database, set(), []).skipped == "the database tests did not run"
    failed = finished(configured(), pytest.ExitCode.TESTS_FAILED)
    assert shared._status_coverage(failed, set(), []).skipped == "not every test passed"
    unchecked = shared._status_coverage(finished(configured()), set(), ["gw1: it ended without checking them"])
    assert unchecked.skipped == "the responses of a worker were not checked"
    # A session whose conftest does not record the selection (as the sessions other tests start of their own).
    unknown = SimpleNamespace(config=SimpleNamespace(stash=pytest.Stash()), exitstatus=pytest.ExitCode.OK)
    skipped = shared._status_coverage(unknown, set(), []).skipped
    assert skipped == "the run selected part of the suite (its selection was not recorded)"


# -- Whole sessions, with the hooks of tests/conftest.py and a document of three pairs -------------------------------

DECLARED = {"description": "Declared, with no body."}
DOCUMENT = {
    "openapi": "3.1.0",
    "paths": {
        "/api/v1/things": {"post": {"responses": {"201": DECLARED}}},
        "/api/v1/things/{thing_id}": {"get": {"responses": {"200": DECLARED, "404": DECLARED}}},
    },
}
CREATED = 'Record("POST", "/api/v1/things", 201, "", b"")'
FOUND = 'Record("GET", "/api/v1/things/1", 200, "", b"")'
NOT_FOUND = 'Record("GET", "/api/v1/things/2", 404, "", b"")'
MISSING = "GET /api/v1/things/{thing_id} -> 404"
SUBJECT = "every (operation, status) pair of packages/contracts/openapi.json was answered by a test"
SESSION_CONFTEST = """\
import pathlib

import tests.conftest
import tests.openapi_contract
from tests.conftest import (  # noqa: F401
    _contract_exempt,
    database_url,
    pytest_addoption,
    pytest_configure,
    pytest_deselected,
    pytest_sessionfinish,
    pytest_terminal_summary,
    pytest_testnodedown,
)

tests.openapi_contract.CONTRACT_PATH = pathlib.Path(__file__).parent.parent / "openapi.json"
"""
# Nothing listens there: the `database_url` fixture finds no PostgreSQL, and skips (no CI, no TEST_DATABASE_URL).
UNREACHABLE_DATABASE = '\ntests.conftest.DEFAULT_TEST_DATABASE_URL = "postgresql://postgres:postgres@127.0.0.1:1/app"\n'


def project(tmp_path: Path, tests: dict[str, str], conftest: str = "") -> Path:
    """A suite of its own whose configured test path is ``suite``: each test of ``tests`` (by name) runs its body.
    ``conftest`` is added to the suite's conftest."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / "pytest.ini").write_text("[pytest]\ntestpaths = suite\n")
    (tmp_path / "openapi.json").write_text(json.dumps(DOCUMENT))
    suite = tmp_path / "suite"
    suite.mkdir()
    (suite / "conftest.py").write_text(SESSION_CONFTEST + conftest)
    for name, body in tests.items():
        (suite / f"test_{name}.py").write_text(
            f"from tests.openapi_contract import RECORDS, Record\n\n\ndef test_response(request):\n    {body}\n"
        )
    return tmp_path


def answers(record: str) -> str:
    return f"RECORDS.append({record})"


def run(root: Path, *args: str, addopts: str | None = None) -> str:
    """Runs pytest where the project's pytest.ini is, as `pnpm test:api` runs it where pyproject.toml is, with
    ``addopts`` as PYTEST_ADDOPTS. Returns the exit status and the output."""
    env = {
        name: value for name, value in os.environ.items() if name not in ("CI", "TEST_DATABASE_URL", "PYTEST_ADDOPTS")
    }
    env["PYTHONPATH"] = str(API_DIR)
    if addopts is not None:
        env["PYTEST_ADDOPTS"] = addopts
    result = subprocess.run(  # noqa: S603 - fixed arguments, our own interpreter
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", *args],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    return f"exit {result.returncode}\n{result.stdout}{result.stderr}"


def in_two_workers(root: Path, *args: str) -> str:
    """As ``run``, with each test file on a worker of its own where there are two (pytest-xdist, as `-n auto`)."""
    output = run(root, "-n", "2", "--dist", "loadfile", "-v", *args)
    # Without two workers that each ran a test, the run would prove nothing about adding up.
    assert "[gw0]" in output, output
    assert "[gw1]" in output, output
    return output


def test_a_full_run_that_answered_every_declared_pair_passes_and_says_so(tmp_path: Path) -> None:
    root = project(tmp_path, {"created": answers(CREATED), "found": answers(FOUND), "missing": answers(NOT_FOUND)})
    output = run(root)
    assert output.startswith("exit 0\n"), output
    assert f"Checked that {SUBJECT}: 3 pairs." in output


def test_a_full_run_fails_on_a_declared_pair_that_no_test_answered_and_names_it(tmp_path: Path) -> None:
    output = run(project(tmp_path, {"created": answers(CREATED), "found": answers(FOUND)}))
    assert output.startswith("exit 1\n"), output
    assert "2 passed" in output
    assert (
        "1 (operation, status) pair was declared in packages/contracts/openapi.json but answered by no test" in output
    )
    assert f"\n{MISSING}\n" in output
    assert "STATUS_EXEMPTIONS in tests/openapi_contract.py" in output  # where an exemption goes, with its reason


@pytest.mark.parametrize(
    ("args", "reason"),
    [
        (["suite/test_created.py", "suite/test_found.py"], "paths other than the configured testpaths"),
        (["-k", "test_response"], "-k"),
        (["-m", "not slow"], "-m"),
        (["--deselect", "suite/test_created.py::test_response"], "--deselect"),
    ],
    ids=["named paths", "-k", "-m", "--deselect"],
)
def test_a_run_of_part_of_the_suite_does_not_fail_on_pairs_it_did_not_exercise(
    tmp_path: Path, args: list[str], reason: str
) -> None:
    output = run(project(tmp_path, {"created": answers(CREATED), "found": answers(FOUND)}), *args)
    assert output.startswith("exit 0\n"), output
    assert f"Not checked that {SUBJECT}: the run selected part of the suite ({reason})." in output
    assert MISSING not in output


TWO_OF_THREE = "suite/test_created.py suite/test_found.py"


@pytest.mark.parametrize(
    ("args", "addopts", "reason"),
    [
        (["-o", f"testpaths={TWO_OF_THREE}"], None, "-o testpaths"),
        (["-o", "python_files=test_created.py test_found.py"], None, "-o python_files"),
        ([], f"-o 'testpaths={TWO_OF_THREE}'", "-o testpaths"),
        (["-c", "two-of-three.ini"], None, "-c"),
    ],
    ids=["-o testpaths", "-o python_files", "PYTEST_ADDOPTS", "-c"],
)
def test_a_run_that_replaces_the_configuration_of_the_suite_does_not_fail_on_pairs_it_did_not_exercise(
    tmp_path: Path, args: list[str], addopts: str | None, reason: str
) -> None:
    """The run collects the test paths its configuration names, but that configuration is not the suite's: the third
    test, which answers the third pair, is never collected."""
    tests = {"created": answers(CREATED), "found": answers(FOUND), "missing": answers(NOT_FOUND)}
    root = project(tmp_path, tests)
    (root / "two-of-three.ini").write_text(f"[pytest]\ntestpaths = {TWO_OF_THREE}\n")
    output = run(root, *args, addopts=addopts)
    assert output.startswith("exit 0\n"), output
    assert "2 passed" in output
    assert f"Not checked that {SUBJECT}: the run selected part of the suite ({reason})." in output
    assert MISSING not in output


@pytest.mark.parametrize("workers", [0, 2], ids=["serial", "two workers"])
def test_a_run_from_which_a_plugin_deselected_a_test_is_not_judged(tmp_path: Path, workers: int) -> None:
    """No option narrows the selection, but a test was deselected all the same."""
    deselecting = (
        "\n\ndef pytest_collection_modifyitems(config, items):\n"
        "    dropped = [item for item in items if 'missing' in item.nodeid]\n"
        "    items[:] = [item for item in items if item not in dropped]\n"
        "    config.hook.pytest_deselected(items=dropped)\n"
    )
    tests = {"created": answers(CREATED), "found": answers(FOUND), "missing": answers(NOT_FOUND)}
    root = project(tmp_path, tests, deselecting)
    output = in_two_workers(root) if workers else run(root)
    assert output.startswith("exit 0\n"), output
    assert f"Not checked that {SUBJECT}: 1 test was deselected." in output


def test_a_run_in_which_a_test_failed_is_not_judged_on_its_pairs(tmp_path: Path) -> None:
    output = run(project(tmp_path, {"created": answers(CREATED), "found": "assert False"}))
    assert output.startswith("exit 1\n"), output
    assert "1 failed, 1 passed" in output
    assert f"Not checked that {SUBJECT}: not every test passed." in output
    assert "answered by no test" not in output


def test_the_pairs_that_tests_on_different_workers_answered_add_up(tmp_path: Path) -> None:
    complete = project(
        tmp_path / "complete", {"created": answers(CREATED), "found": answers(FOUND), "missing": answers(NOT_FOUND)}
    )
    output = in_two_workers(complete)
    assert output.startswith("exit 0\n"), output
    assert f"Checked that {SUBJECT}: 3 pairs." in output
    incomplete = in_two_workers(
        project(tmp_path / "incomplete", {"created": answers(CREATED), "found": answers(FOUND)})
    )
    assert incomplete.startswith("exit 1\n"), incomplete
    assert f"\n{MISSING}\n" in incomplete


def test_an_exemption_covers_a_pair_with_its_reason_and_one_that_does_not_apply_fails_the_run(
    tmp_path: Path,
) -> None:
    exempt = (
        "\ntests.conftest.STATUS_EXEMPTIONS = {\n"
        '    ("GET", "/api/v1/things/{thing_id}", "404"): "no test can make it",\n'
        '    ("GET", "/api/v1/things/{thing_id}", "200"): "was untested",\n'
        "}\n"
    )
    root = project(tmp_path, {"created": answers(CREATED), "found": answers(FOUND)}, exempt)
    output = run(root)
    assert output.startswith("exit 1\n"), output
    assert "answered by no test" not in output
    assert "1 exemption does not apply (tests/openapi_contract.py)" in output
    assert "GET /api/v1/things/{thing_id} -> 200: answered (was untested)" in output
    (root / "suite" / "test_found.py").unlink()  # nothing answers the second pair now: its exemption applies
    output = run(root)
    assert output.startswith("exit 0\n"), output
    assert f"Checked that {SUBJECT}: 3 pairs, 2 exempt." in output


def test_a_full_run_fails_on_an_exemption_that_gives_no_reason(tmp_path: Path) -> None:
    exempt = '\ntests.conftest.STATUS_EXEMPTIONS = {("GET", "/api/v1/things/{thing_id}", "404"): " "}\n'
    output = run(project(tmp_path, {"created": answers(CREATED), "found": answers(FOUND)}, exempt))
    assert output.startswith("exit 1\n"), output
    assert f"\n{MISSING}\n" in output  # not exempt: still a pair that no test answered
    assert "1 exemption does not apply (tests/openapi_contract.py)" in output
    assert f"\n{MISSING}: no reason given\n" in output


@pytest.mark.parametrize("workers", [0, 2], ids=["serial", "two workers"])
def test_a_run_whose_database_tests_were_skipped_is_not_judged(tmp_path: Path, workers: int) -> None:
    """Locally, an unreachable PostgreSQL skips the database tests: the pairs they answer are unknown."""
    tests = {
        "created": answers(CREATED),
        "found": answers(FOUND),
        "missing": f"request.getfixturevalue('database_url')\n    {answers(NOT_FOUND)}",
    }
    root = project(tmp_path, tests, UNREACHABLE_DATABASE)
    output = in_two_workers(root) if workers else run(root)
    assert output.startswith("exit 0\n"), output
    assert "2 passed, 1 skipped" in output
    assert f"Not checked that {SUBJECT}: the database tests did not run." in output


# -- The commands that run the whole suite are full runs ------------------------------------------------------------

SELECTION_PROBE = """\
import pytest

from tests.conftest import narrowed_selection


@pytest.hookimpl(tryfirst=True)
def pytest_cmdline_main(config):
    print(f"narrowed: {narrowed_selection(config)}")
    return 0
"""


def whole_suite_commands() -> dict[str, list[str]]:
    """The pytest arguments of each command that runs the whole suite, read where the repository defines it."""
    scripts = json.loads((REPO / "package.json").read_text())["scripts"]
    prefix, found, test_api = scripts["test:api"].partition("uv run pytest")
    assert (prefix, found) == ("cd apps/api && ", "uv run pytest"), scripts["test:api"]
    verify = re.search(r'uv\("api-tests", "[^"]*", (\[[^\]]*\])', (REPO / "scripts/lib/verify.mjs").read_text())
    assert verify, "scripts/lib/verify.mjs has no api-tests step in the form this test reads"
    api_tests = json.loads(verify.group(1))
    new_module = re.search(
        r'uv\((\["pytest",[^\]]*\]), "API tests"', (REPO / "scripts/test-new-module.mjs").read_text()
    )
    assert new_module, "scripts/test-new-module.mjs has no whole-suite pytest run in the form this test reads"
    whole_run = json.loads(new_module.group(1))
    assert api_tests[0] == whole_run[0] == "pytest"
    return {
        "pnpm test:api": test_api.split(),
        # verify adds --require-db unless --no-db (scripts/tests/verify.test.mjs).
        "pnpm verify, and CI's API job": [*api_tests[1:], "--require-db"],
        "pnpm verify --no-db": api_tests[1:],
        "pnpm test:new-module": whole_run[1:],
    }


def selection(tmp_path: Path, args: list[str]) -> str:
    """How the suite's own configuration judges a run with ``args``, started where `pnpm test:api` starts it. The probe
    answers before any test is collected."""
    (tmp_path / "selection_probe.py").write_text(SELECTION_PROBE)
    env = {name: value for name, value in os.environ.items() if name != "PYTEST_ADDOPTS"}
    env["PYTHONPATH"] = str(tmp_path)
    result = subprocess.run(  # noqa: S603 - fixed arguments, our own interpreter
        [sys.executable, "-m", "pytest", *args, "-p", "selection_probe"],
        cwd=API_DIR,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    found = re.search(r"^narrowed: (.*)$", result.stdout, re.MULTILINE)
    assert result.returncode == 0, result.stdout + result.stderr
    assert found, result.stdout + result.stderr
    return found.group(1)


def test_the_commands_that_run_the_whole_suite_are_full_runs_so_the_check_always_runs_there(tmp_path: Path) -> None:
    """An option added to one of them that narrows the selection (`-m "not sandbox"`, say) would stop the check there
    without a failure; this test fails instead. The run of part of the suite below shows that the probe can tell."""
    commands = whole_suite_commands()
    assert {name: selection(tmp_path, args) for name, args in commands.items()} == dict.fromkeys(commands, "None")
    assert selection(tmp_path, ["-m", "db", *commands["pnpm test:api"]]) == "-m"  # pnpm test:supabase's selection
    assert selection(tmp_path, ["tests/unit", *commands["pnpm test:api"]]) == PATHS


def test_a_run_that_replaces_the_configuration_of_the_suite_is_told_apart_as_pytest_reads_its_options(
    tmp_path: Path,
) -> None:
    """Read by pytest itself from the command line and the suite's own configuration, whose addopts has
    --strict-markers (an override pytest records, which decides nothing collected: the commands above stay full runs)."""
    assert selection(tmp_path, ["-o", "testpaths=tests/unit"]) == "-o testpaths"
    assert selection(tmp_path, ["-o", "python_files=test_errors.py"]) == "-o python_files"
    assert selection(tmp_path, ["-c", str(API_DIR / "pyproject.toml")]) == "-c"
    assert selection(tmp_path, ["--rootdir", str(API_DIR)]) == "--rootdir"
