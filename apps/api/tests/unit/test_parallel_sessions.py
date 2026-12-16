"""``pnpm test:api`` runs the tests in parallel (pytest-xdist, ``-n auto``): each worker is a session of its own, and
only the controller's exit status reaches the shell. The end-of-session contract check (DEC-007) must still decide the
run: each worker hands the problems of the responses its tests recorded to the controller, which adds them up."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import tests.conftest as shared

API_DIR = Path(__file__).resolve().parents[2]
SESSION_CONFTEST = (
    "from tests.conftest import (  # noqa: F401\n"
    "    _contract_exempt,\n"
    "    pytest_sessionfinish,\n"
    "    pytest_terminal_summary,\n"
    "    pytest_testnodedown,\n"
    ")\n"
)
DIFFERS = 'Record("GET", "/api/v1/me", 200, "text/html", b"<html>")'
CONFORMS = (
    'Record("GET", "/api/v1/me", 200, "application/json", b\'{"user_id": "00000000-0000-4000-8000-000000000000"}\')'
)
PROBLEM = "GET /api/v1/me -> 200: sent as text/html, the document declares application/json"
# A document with a keyword the checker does not understand ("pattern"): checking a response against it raises.
UNKNOWN_KEYWORD = {
    "openapi": "3.1.0",
    "paths": {
        "/api/v1/me": {"get": {"responses": {"200": {"content": {"application/json": {"schema": {"pattern": "^x$"}}}}}}}
    },
}


def run_in_two_workers(tmp_path: Path, first: str, second: str, conftest: str = "") -> str:
    """A parallel session of its own in which one test records ``first`` and another ``second``, each test in a file of
    its own and each file on a worker of its own (``--dist loadfile``). ``conftest`` is added to the session's
    conftest. Returns the exit status and the output."""
    (tmp_path / "conftest.py").write_text(SESSION_CONFTEST + conftest)
    for name, record in (("first", first), ("second", second)):
        (tmp_path / f"test_{name}.py").write_text(
            f"from tests.openapi_contract import RECORDS, Record\n\n\ndef test_response():\n    RECORDS.append({record})\n"
        )
    result = subprocess.run(  # noqa: S603 - fixed arguments, our own interpreter
        [
            sys.executable,
            "-m",
            "pytest",
            "-p",
            "no:cacheprovider",
            "-c",
            str(API_DIR / "pyproject.toml"),
            "-n",
            "2",
            "--dist",
            "loadfile",
            "-v",
            str(tmp_path),
        ],
        cwd=API_DIR,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    output = result.stdout + result.stderr
    # Without two workers each running one test, these tests would prove nothing about adding up.
    assert "[gw0]" in output, output
    assert "[gw1]" in output, output
    assert "2 passed" in output, output
    return f"exit {result.returncode}\n{output}"


def test_a_parallel_run_in_which_one_worker_saw_a_response_the_document_does_not_describe_fails(
    tmp_path: Path,
) -> None:
    output = run_in_two_workers(tmp_path, CONFORMS, DIFFERS)
    assert output.startswith("exit 1\n"), output
    assert "1 responses differ from packages/contracts/openapi.json" in output
    assert PROBLEM in output
    assert f"{PROBLEM} (x" not in output


def test_the_problems_the_workers_saw_are_added_up(tmp_path: Path) -> None:
    output = run_in_two_workers(tmp_path, DIFFERS, DIFFERS)
    assert output.startswith("exit 1\n"), output
    assert "1 responses differ from packages/contracts/openapi.json" in output
    assert f"{PROBLEM} (x2)" in output


def test_a_parallel_run_whose_responses_all_conform_passes(tmp_path: Path) -> None:
    output = run_in_two_workers(tmp_path, CONFORMS, CONFORMS)
    assert output.startswith("exit 0\n"), output
    assert "responses differ" not in output


def test_a_worker_whose_contract_check_raises_fails_the_run_and_says_why(tmp_path: Path) -> None:
    """The checker raises for a keyword it does not understand, so that a pass is never one it could not judge. Raised
    in a worker, the error would end only that worker's session, and the controller would pass the run without that
    worker's counts: the worker hands the error to the controller instead."""
    document = tmp_path / "openapi.json"
    document.write_text(json.dumps(UNKNOWN_KEYWORD))
    output = run_in_two_workers(
        tmp_path,
        'Record("GET", "/api/v1/me", 200, "application/json", b\'"x"\')',
        'Record("GET", "/api/v1/elsewhere", 200, "application/json", b"{}")',  # no operation: nothing to check
        conftest=f"\nimport pathlib\nimport tests.openapi_contract\n\n"
        f"tests.openapi_contract.CONTRACT_PATH = pathlib.Path({str(document)!r})\n",
    )
    assert output.startswith("exit 1\n"), output
    assert "The responses of 1 worker were not checked against packages/contracts/openapi.json" in output
    assert "UnsupportedSchemaError: $: keyword(s) ['pattern'] are not understood by tests/openapi_contract.py" in output
    assert "responses differ" not in output


def controller() -> SimpleNamespace:
    """The controller's side of a parallel run: a session whose tests all passed, as the xdist hooks see it."""
    return SimpleNamespace(config=SimpleNamespace(stash=pytest.Stash()), exitstatus=pytest.ExitCode.OK)


def down(session: SimpleNamespace, worker: str, error: object = None, **output: object) -> None:
    """``pytest_testnodedown`` for ``worker``. Without ``output`` the node has none, as when a worker crashes."""
    node = SimpleNamespace(config=session.config, gateway=SimpleNamespace(id=worker))
    if output:
        node.workeroutput = output
    shared.pytest_testnodedown(node, error)


def test_a_worker_that_went_down_without_counts_fails_the_run(monkeypatch: pytest.MonkeyPatch) -> None:
    """Its responses were never checked, whatever ended it: a pass would claim more than the run showed."""
    monkeypatch.setattr(shared, "RECORDS", [])  # the controller runs no test and records nothing itself
    session = controller()
    down(session, "gw0", contract_problem_counts={})
    down(session, "gw1", error="Not properly terminated")  # crashed after its last test
    down(session, "gw2", exitstatus=0)  # finished, but sent no counts
    down(session, "gw3", contract_error="UnsupportedSchemaError: $: keyword(s) ['pattern'] are not understood")
    down(session, "gw3", error="keyboard-interrupt")  # a worker that stops early is reported twice, and taken once
    shared.pytest_sessionfinish(session, pytest.ExitCode.OK)  # type: ignore[arg-type]
    assert session.exitstatus == pytest.ExitCode.TESTS_FAILED
    assert session.config.stash[shared.CONTRACT_PROBLEMS] == []
    assert session.config.stash[shared.CONTRACT_UNCHECKED] == [
        "gw1: it went down before it checked them (Not properly terminated)",
        "gw2: it ended without checking them",
        "gw3: its check raised UnsupportedSchemaError: $: keyword(s) ['pattern'] are not understood",
    ]


def test_workers_that_all_sent_their_counts_leave_the_run_to_its_tests(monkeypatch: pytest.MonkeyPatch) -> None:
    """The control: counts from every worker, the first one also reported down a second time, and none with a problem."""
    monkeypatch.setattr(shared, "RECORDS", [])
    session = controller()
    down(session, "gw0", contract_problem_counts={})
    down(session, "gw0", error="keyboard-interrupt", contract_problem_counts={})
    down(session, "gw1", contract_problem_counts={})
    shared.pytest_sessionfinish(session, pytest.ExitCode.OK)  # type: ignore[arg-type]
    assert session.exitstatus == pytest.ExitCode.OK
    assert session.config.stash[shared.CONTRACT_PROBLEMS] == []
    assert session.config.stash[shared.CONTRACT_UNCHECKED] == []
