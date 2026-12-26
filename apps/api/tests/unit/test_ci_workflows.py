"""The workflow files are part of the security model (CI-SEC-03, CI-SEC-04, MIG-05, SEC-05).

Actions are pinned to commits, pull request checks receive no secrets, the secret scan needs no license and
fails on a planted secret, and the migration workflow can only be started by a person and only touches the
environment that person chose.
"""

from __future__ import annotations

import copy
import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[4]
WORKFLOWS = REPO_ROOT / ".github" / "workflows"
SHA_PIN = re.compile(r"^[\w.-]+/[\w.-]+(?:/[\w./-]+)?@[0-9a-f]{40}$")


def load(name: str) -> dict[str, Any]:
    parsed: dict[str, Any] = yaml.safe_load((WORKFLOWS / name).read_text())
    return parsed


def triggers(workflow: dict[str, Any]) -> dict[str, Any]:
    """YAML 1.1 reads the key `on` as the boolean True."""
    found = workflow.get("on", workflow.get(True))
    return found if isinstance(found, dict) else {}


def steps(workflow: dict[str, Any], job: str) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = workflow["jobs"][job]["steps"]
    return found


# The keys the `api` and `web` jobs use. GitHub reports a job that did not run (`if`, `needs` on a skipped job, a
# `strategy` matrix with no values) as successful, so a required check would pass without a single step running;
# `continue-on-error` turns a failure into a pass. A key outside this set is reviewed before it is added here.
VERIFY_JOB_KEYS = frozenset({"name", "runs-on", "timeout-minutes", "services", "defaults", "steps"})


def unexpected_job_keys(workflow: dict[str, Any], job: str) -> list[str]:
    return sorted(set(workflow["jobs"][job]) - VERIFY_JOB_KEYS)


def workflow_files(directory: Path = WORKFLOWS) -> list[Path]:
    """Every workflow GitHub runs: it reads ``.yml`` and ``.yaml`` alike. A list with none would leave the checks below
    without cases, and pytest skips a test that has none, so it fails here instead."""
    found = sorted([*directory.glob("*.yml"), *directory.glob("*.yaml")])
    assert found, f"no workflow files in {directory}"
    return found


def test_the_workflow_list_covers_both_suffixes(tmp_path: Path) -> None:
    for name in ("a.yml", "b.yaml", "c.txt"):
        (tmp_path / name).write_text("jobs: {}\n")
    assert [path.name for path in workflow_files(tmp_path)] == ["a.yml", "b.yaml"]
    with pytest.raises(AssertionError, match="no workflow files"):
        workflow_files(tmp_path / "missing")
    assert {path.name for path in workflow_files()} >= {"ci.yml", "db-migrate.yml"}


@pytest.mark.parametrize("path", workflow_files(), ids=lambda p: p.name)
def test_every_action_is_pinned_to_a_commit(path: Path) -> None:
    workflow = yaml.safe_load(path.read_text())
    unpinned = [
        step["uses"]
        for job in workflow["jobs"].values()
        for step in job.get("steps", [])
        if "uses" in step and not SHA_PIN.match(step["uses"])
    ]
    assert unpinned == []


# -- CI (pull requests, including forks, receive no secrets) --------------------------------------------------


def test_ci_receives_no_secrets_and_never_runs_on_pull_request_target() -> None:
    text = (WORKFLOWS / "ci.yml").read_text()
    assert not re.search(r"\$\{\{\s*secrets\.", text)
    assert "GITHUB_TOKEN" not in text
    assert "pull_request_target" not in text
    assert load("ci.yml")["permissions"] == {"contents": "read"}


@pytest.mark.parametrize("job", ["api", "web"])
def test_the_api_and_web_jobs_run_exactly_what_pnpm_verify_runs_for_the_job(job: str) -> None:
    """CI and `pnpm verify` share one step list. Another command, a flag that narrows the run (--skip, --only,
    --quick, --offline, --no-db), or a step that may fail without failing the job would leave CI green on
    checks it did not make. So would a job that may be skipped or may fail without failing."""
    workflow = load("ci.yml")
    verify = [step for step in steps(workflow, job) if "verify.mjs" in step.get("run", "")]
    assert [step["run"].strip() for step in verify] == [f"node scripts/verify.mjs --job {job}"]
    assert "if" not in verify[0]
    assert not verify[0].get("continue-on-error")
    assert unexpected_job_keys(workflow, job) == [], (
        f"job {job} has keys that can skip it or let it fail without failing the check: review them, "
        "then add them to VERIFY_JOB_KEYS"
    )


@pytest.mark.parametrize("job", ["api", "web"])
@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("if", "${{ false }}"),
        ("needs", ["secrets"]),
        ("strategy", {"matrix": {"os": []}}),
        ("strategy", {}),
        ("continue-on-error", True),
        ("uses", "./.github/workflows/other.yml"),
    ],
)
def test_the_job_key_check_flags_a_job_that_can_pass_without_running(job: str, key: str, value: Any) -> None:
    """The control for the test above: each key that skips a job or lets it fail unnoticed is seen on the real
    workflow with that key added."""
    workflow = copy.deepcopy(load("ci.yml"))
    workflow["jobs"][job][key] = value
    assert unexpected_job_keys(workflow, job) == [key]


# The commit a change goes onto: the pull request's base, or the commit a push replaced (all zeros when the push
# created the branch; verify then reports the step SKIPPED).
CONTRACT_BASE = "${{ github.event.pull_request.base.sha || github.event.before }}"


def contract_base_problems(workflow: dict[str, Any]) -> list[str]:
    """What keeps the web job's contract compatibility step (verify's `contracts-compat`) from comparing the
    document with its merge base: CONTRACT_BASE must name the commit the change goes onto, the checkout must hold
    the history back to their merge base (the job keeps no credentials, so no later step can fetch more), and HEAD
    must be the commit GitHub tests, not one a `ref` chose."""
    problems: list[str] = []
    job = workflow["jobs"]["web"]
    checkouts = [s for s in job["steps"] if s.get("uses", "").startswith("actions/checkout@")]
    options = checkouts[0].get("with", {}) if len(checkouts) == 1 else {}
    if options.get("fetch-depth") != 0:
        problems.append("fetch-depth")
    if options.get("persist-credentials") is not False:
        problems.append("persist-credentials")
    if "ref" in options:
        problems.append("ref")
    verify = [s for s in job["steps"] if "verify.mjs" in s.get("run", "")]
    if len(verify) != 1 or verify[0].get("env", {}).get("CONTRACT_BASE") != CONTRACT_BASE:
        problems.append("CONTRACT_BASE")
    return problems


def test_the_web_job_names_the_base_of_the_contract_check_and_holds_its_history() -> None:
    assert contract_base_problems(load("ci.yml")) == []


Change = Callable[[dict[str, Any]], None]


def _set_checkout(key: str, value: Any) -> Change:
    def change(workflow: dict[str, Any]) -> None:
        checkout = next(s for s in steps(workflow, "web") if s.get("uses", "").startswith("actions/checkout@"))
        if value is None:
            del checkout["with"][key]
        else:
            checkout["with"][key] = value

    return change


def _set_contract_base(value: str | None) -> Change:
    def change(workflow: dict[str, Any]) -> None:
        verify = next(s for s in steps(workflow, "web") if "verify.mjs" in s.get("run", ""))
        if value is None:
            del verify["env"]["CONTRACT_BASE"]
        else:
            verify["env"]["CONTRACT_BASE"] = value

    return change


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        (_set_checkout("fetch-depth", None), "fetch-depth"),  # the default, 1: no parent, no base
        (_set_checkout("fetch-depth", 2), "fetch-depth"),  # a push of several commits replaced one further back
        (_set_checkout("persist-credentials", None), "persist-credentials"),
        (_set_checkout("ref", "${{ github.event.pull_request.head.sha }}"), "ref"),
        (_set_contract_base(None), "CONTRACT_BASE"),
        (_set_contract_base("${{ github.event.pull_request.base.sha }}"), "CONTRACT_BASE"),  # empty on a push
        (_set_contract_base("HEAD"), "CONTRACT_BASE"),  # the document compared with itself
    ],
    ids=["no-depth", "depth-2", "credentials", "ref", "no-base", "pull-requests-only", "head"],
)
def test_the_contract_base_check_flags_each_way_the_wiring_breaks(change: Change, problem: str) -> None:
    """The control for the test above: the real workflow with one thing changed."""
    workflow = copy.deepcopy(load("ci.yml"))
    change(workflow)
    assert contract_base_problems(workflow) == [problem]


def ci_python() -> str:
    """The release `pnpm verify` calls CI's (scripts/lib/verify.mjs), which `pnpm api:sync` installs."""
    found = re.search(
        r'^export const CI_PYTHON = "(\d+\.\d+\.\d+)";$',
        (REPO_ROOT / "scripts" / "lib" / "verify.mjs").read_text(),
        re.M,
    )
    assert found, "scripts/lib/verify.mjs no longer names CI_PYTHON"
    return found[1]


def unpinned_python(workflow: dict[str, Any], release: str) -> list[str]:
    """Jobs that install uv without naming the release. Without it uv takes the runner's system Python, another
    patch release, whose standard library can answer differently (`ipaddress`, `urllib.parse`). The deployment check
    is left to choose as the platform does, which reads major.minor only."""
    return sorted(
        name
        for name, job in workflow["jobs"].items()
        for step in job.get("steps", [])
        if step.get("uses", "").startswith("astral-sh/setup-uv@")
        and name != "deploy-config"
        and step.get("with", {}).get("python-version") != release
    )


@pytest.mark.parametrize("path", workflow_files(), ids=lambda p: p.name)
def test_every_job_that_runs_the_api_names_the_python_release_developers_get(path: Path) -> None:
    assert unpinned_python(load(path.name), ci_python()) == []


def test_the_python_release_is_one_of_the_version_file_and_the_check_sees_a_job_without_it() -> None:
    assert ci_python().startswith((REPO_ROOT / "apps" / "api" / ".python-version").read_text().strip() + ".")
    workflow = copy.deepcopy(load("ci.yml"))
    uv = next(step for step in workflow["jobs"]["api"]["steps"] if "setup-uv" in step.get("uses", ""))
    del uv["with"]["python-version"]
    assert unpinned_python(workflow, ci_python()) == ["api"]


def test_every_workflow_installs_one_uv() -> None:
    """The Python audit reads the uv of ci.yml (scripts/pip-audit-locked.sh). Another one elsewhere, as in the
    migration workflow, which holds the database owner's password, would have an advisory nobody hears of."""
    pins = [
        (path.name, step.get("with", {}).get("version"))
        for path in workflow_files()
        for job in load(path.name)["jobs"].values()
        for step in job.get("steps", [])
        if step.get("uses", "").startswith("astral-sh/setup-uv@")
    ]
    versions = {version for _, version in pins}
    assert len(versions) == 1, pins
    assert None not in versions, pins


def test_python_dependencies_install_from_a_lock_that_must_be_current() -> None:
    """`uv sync --frozen` (or UV_FROZEN) installs what uv.lock says after pyproject.toml has moved on, and CI
    passes; `--locked` fails the job. Each job that installs the API's dependencies says so."""
    installs: dict[str, set[str]] = {}
    for path in workflow_files():
        workflow = load(path.name)
        assert "UV_FROZEN" not in json.dumps(workflow), f"{path.name} sets UV_FROZEN"
        for name, job in workflow["jobs"].items():
            for step in job.get("steps", []):
                for line in step.get("run", "").splitlines():
                    if "uv sync" in line:
                        assert "--locked" in line.split(), line
                        assert "--frozen" not in line.split(), line
                        installs.setdefault(path.name, set()).add(name)
    assert installs == {"ci.yml": {"api", "api-supabase", "deploy-config"}, "db-migrate.yml": {"migrate"}}
    assert load("db-migrate.yml")["env"].get("UV_LOCKED") == "1"  # the migration's `uv run` asserts the lock too


def setup_node_without_pnpm(workflow: dict[str, Any]) -> list[str]:
    """The jobs where actions/setup-node runs before any step installs pnpm, with its package-manager cache on."""
    found: list[str] = []
    for name, job in workflow["jobs"].items():
        pnpm_installed = False
        for step in job.get("steps", []):
            uses = step.get("uses", "")
            if uses.startswith("pnpm/action-setup@"):
                pnpm_installed = True
            if (
                uses.startswith("actions/setup-node@")
                and not pnpm_installed
                and step.get("with", {}).get("package-manager-cache") is not False
            ):
                found.append(name)
    return found


@pytest.mark.parametrize("path", workflow_files(), ids=lambda p: p.name)
def test_setup_node_does_not_look_for_a_pnpm_the_job_never_installed(path: Path) -> None:
    """The first remote run of CI (2026-11-01): the `api` and `api-supabase` jobs stopped at actions/setup-node with
    "Unable to locate executable file: pnpm". Its package-manager cache is on by default and followed the
    "packageManager": "pnpm@..." field of package.json, which no unit test or local run of `pnpm verify` can
    show; from version 6 on it follows npm's only. A job that installs pnpm first (pnpm/action-setup) may keep the
    cache; any other turns it off."""
    assert setup_node_without_pnpm(load(path.name)) == []


def test_the_setup_node_check_flags_the_two_jobs_that_failed_remotely() -> None:
    """The control for the test above: the real workflow without the line that fixed the two jobs."""
    workflow = copy.deepcopy(load("ci.yml"))
    for job in ("api", "api-supabase"):
        for step in workflow["jobs"][job]["steps"]:
            if step.get("uses", "").startswith("actions/setup-node@"):
                del step["with"]["package-manager-cache"]
    assert setup_node_without_pnpm(workflow) == ["api", "api-supabase"]


def test_deploy_config_runs_without_credentials_or_telemetry() -> None:
    job = load("ci.yml")["jobs"]["deploy-config"]
    assert job["env"]["VERCEL_TELEMETRY_DISABLED"] == "1"
    assert "permissions" not in job
    assert "VERCEL_TOKEN" not in json.dumps(job)
    commands = " ".join(step.get("run", "") for step in job["steps"])
    assert "pnpm test:vercel-build" in commands
    assert "--no-dev" in commands  # the production dependency set, as Vercel installs it


def test_the_vercel_cli_is_pinned_exactly() -> None:
    version = json.loads((REPO_ROOT / "package.json").read_text())["devDependencies"]["vercel"]
    assert re.fullmatch(r"\d+\.\d+\.\d+", version), version


def test_the_secret_scan_is_the_pinned_licence_free_cli() -> None:
    ci = load("ci.yml")
    job = ci["jobs"]["secrets"]
    assert not [s for s in job["steps"] if "gitleaks-action" in s.get("uses", "")]
    assert re.fullmatch(r"\d+\.\d+\.\d+", job["env"]["GITLEAKS_VERSION"])
    assert re.fullmatch(r"[0-9a-f]{64}", job["env"]["GITLEAKS_SHA256"])
    install = next(s["run"] for s in job["steps"] if s.get("name", "").startswith("Install gitleaks"))
    assert "sha256sum --check --strict" in install
    names = [s.get("name", "") for s in job["steps"]]
    assert any("self-test" in n for n in names), "the scanner must be shown to flag a planted secret"
    scan = next(s["run"] for s in job["steps"] if s.get("name", "").startswith("Scan the full history"))
    assert "gitleaks git" in scan
    assert "--config .gitleaks.toml" in scan
    assert next(s for s in job["steps"] if "actions/checkout" in s.get("uses", ""))["with"]["fetch-depth"] == 0


def test_the_hook_pins_the_same_gitleaks_version_by_digest() -> None:
    hook = (REPO_ROOT / "scripts" / "git-hooks" / "pre-commit").read_text()
    pinned = re.search(r'GITLEAKS_IMAGE="[\w./-]+:v(\d+\.\d+\.\d+)@sha256:[0-9a-f]{64}"', hook)
    assert pinned, "the container fallback must be pinned by digest"
    assert pinned.group(1) == load("ci.yml")["jobs"]["secrets"]["env"]["GITLEAKS_VERSION"]
    assert "neither gitleaks nor Docker is installed" in hook


# -- the migration workflow -----------------------------------------------------------------------------------


def test_migrations_run_only_when_a_person_starts_the_workflow() -> None:
    workflow = load("db-migrate.yml")
    assert set(triggers(workflow)) == {"workflow_dispatch"}


def test_the_person_chooses_the_environment_and_the_job_uses_it() -> None:
    workflow = load("db-migrate.yml")
    choice = triggers(workflow)["workflow_dispatch"]["inputs"]["environment"]
    assert choice["type"] == "choice"
    assert choice["options"] == ["preview", "production"]
    job = workflow["jobs"]["migrate"]
    assert job["environment"] == "${{ inputs.environment }}"  # required reviewers gate it (an owner setting)
    assert job["if"] == "github.ref == format('refs/heads/{0}', github.event.repository.default_branch)"


def test_the_migration_job_has_least_privilege_and_one_secret() -> None:
    workflow = load("db-migrate.yml")
    assert workflow["permissions"] == {"contents": "read"}
    assert "permissions" not in workflow["jobs"]["migrate"]
    text = (WORKFLOWS / "db-migrate.yml").read_text()
    assert set(re.findall(r"\$\{\{\s*secrets\.(\w+)", text)) == {"MIGRATION_DATABASE_URL"}
    checkout = next(s for s in steps(workflow, "migrate") if "actions/checkout" in s.get("uses", ""))
    assert checkout["with"]["persist-credentials"] is False


def test_the_migration_job_applies_through_the_project_cli_and_never_echoes_the_secret() -> None:
    workflow = load("db-migrate.yml")
    run_steps = [s for s in steps(workflow, "migrate") if "run" in s]
    assert [s["run"] for s in run_steps if "db:migrate" in s["run"]] == ["pnpm db:migrate --allow-remote"]
    for step in run_steps:
        assert "${{" not in step["run"], "expressions go through env:, never into the script text"
        assert "set -x" not in step["run"]
        assert not re.search(r"(echo|printf|cat)[^\n]*\$\{?MIGRATION_DATABASE_URL", step["run"])
    concurrency = workflow["concurrency"]
    assert concurrency["cancel-in-progress"] is False
