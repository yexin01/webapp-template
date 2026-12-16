"""The root vercel.json is the deployment baseline: one Vercel project with Services (DEC-001).

Vercel reads routing, crons, and per-service function settings from this one file. The CI job
`deploy-config` checks what `vercel build` makes of it; these tests check the file itself, fast. They also hold the
code's own timings (the leases, a job's time budget) against the API function's duration, which is set here.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from app.kernel.application.job_guard import LEASE_SECONDS
from app.kernel.infrastructure.config import CoreSettings
from app.kernel.jobs import TIME_BUDGET_SECONDS

REPO_ROOT = Path(__file__).resolve().parents[4]
CONFIG_PATH = REPO_ROOT / "vercel.json"

# https://vercel.com/docs/regions (19 compute regions).
VERCEL_REGIONS = {
    "arn1", "bom1", "cdg1", "cle1", "cpt1", "dub1", "fra1", "gru1", "hkg1", "hnd1",
    "iad1", "icn1", "kix1", "lhr1", "pdx1", "sfo1", "sin1", "syd1", "yul1",
}  # fmt: skip
# With `services` present, Vercel rejects these at the top level: each belongs to the service that owns it.
BUILD_AND_RUNTIME_KEYS = {
    "functions", "framework", "buildCommand", "installCommand", "devCommand", "ignoreCommand", "outputDirectory",
}  # fmt: skip
# How long a function may run, in seconds, with Fluid compute (on by default):
# https://vercel.com/docs/functions/configuring-functions/duration
DEFAULT_DURATION = 300  # a function with no maxDuration of its own, and the most that Hobby allows
GA_MAX_DURATION = 800  # the most that Pro and Enterprise generally allow, which the dashboard can set as the default
BETA_MAX_DURATION = 1800  # per function, in the extended max duration beta


@pytest.fixture(scope="module")
def config() -> dict[str, Any]:
    parsed: dict[str, Any] = json.loads(CONFIG_PATH.read_text())
    return parsed


def test_the_baseline_is_one_project_with_a_web_and_an_api_service(config: dict[str, Any]) -> None:
    services = config["services"]
    assert set(services) == {"web", "api"}
    assert services["web"]["root"] == "apps/web"
    assert services["api"]["root"] == "apps/api"
    for service in services.values():
        assert (REPO_ROOT / service["root"]).is_dir()
    assert (REPO_ROOT / "apps" / "api" / services["api"]["entrypoint"]).is_file()


def test_the_web_build_runs_the_bundle_secret_scan(config: dict[str, Any]) -> None:
    """The web service's Vercel build runs the web app's own build script, then the bundle secret scan (ENV-07),
    chained with ``&&`` so that a hit fails the build; the scan names variables and files, never values (decided by
    the owner on 2026-12-16). A local ``pnpm build`` and CI run the package script, without the scan.
    ``scripts/check_vercel_build.py`` checks the same, and that the scan ran inside ``vercel build``."""
    web = config["services"]["web"]
    build, scan = web["buildCommand"].split(" && ")
    assert build == "pnpm run build"
    assert "build" in json.loads((REPO_ROOT / web["root"] / "package.json").read_text())["scripts"]
    program, script = scan.split(" ")
    assert program == "node"
    assert (REPO_ROOT / web["root"] / script).resolve() == (REPO_ROOT / "scripts" / "check-bundle-secrets.mjs")


def test_api_requests_reach_the_api_before_the_web_catch_all(config: dict[str, Any]) -> None:
    rewrites = [(r["source"], r["destination"]) for r in config["rewrites"]]
    assert rewrites == [
        ("/api/v1/(.*)", {"service": "api"}),
        ("/(.*)", {"service": "web"}),
    ]


def test_build_and_runtime_keys_live_in_the_services_not_at_the_top_level(config: dict[str, Any]) -> None:
    assert not BUILD_AND_RUNTIME_KEYS & set(config)


def test_only_the_root_file_configures_vercel(config: dict[str, Any]) -> None:
    """A service's own vercel.json would be a second place for crons that Vercel does not read (DEC-001 proof)."""
    found = [
        p.relative_to(REPO_ROOT).as_posix()
        for p in (REPO_ROOT / "apps").glob("*/vercel.json")
        if "node_modules" not in p.parts
    ]
    assert found == []


def test_the_api_function_runs_in_exactly_one_known_region(config: dict[str, Any]) -> None:
    """One region: the free plan allows one. It must match the database region (docs/deployment.md#set-up-vercel)."""
    function = config["services"]["api"]["functions"]["index.py"]
    assert len(function["regions"]) == 1
    assert set(function["regions"]) <= VERCEL_REGIONS


def test_a_top_level_regions_key_is_not_used(config: dict[str, Any]) -> None:
    """With Services, `vercel build` leaves a top-level `regions` out of the service function's configuration."""
    assert "regions" not in config


def test_the_api_bundle_leaves_out_tests_and_tool_caches(config: dict[str, Any]) -> None:
    exclude = config["services"]["api"]["functions"]["index.py"]["excludeFiles"]
    for pattern in ("tests/**", ".venv/**", ".pytest_cache/**", ".mypy_cache/**", ".ruff_cache/**"):
        assert pattern in exclude


# -- The duration of the API function and the timings that rest on it ----------------------------------------------


def function_durations(config: dict[str, Any]) -> tuple[int, int]:
    """The shortest and the longest a run of the API function may last, in seconds."""
    declared = config["services"]["api"]["functions"]["index.py"].get("maxDuration")
    if declared is None:
        return DEFAULT_DURATION, GA_MAX_DURATION  # nothing configured: the default, or what the dashboard can grant
    assert isinstance(declared, int)
    assert 1 <= declared <= BETA_MAX_DURATION, f"maxDuration {declared} is beyond what Vercel allows"
    return declared, declared


# The code's own leases, in seconds.
LEASES = {
    "job_guard.LEASE_SECONDS": LEASE_SECONDS,
    "the OUTBOX_LEASE_SECONDS default": CoreSettings.model_fields["outbox_lease_seconds"].default,
}


def lease_problems(longest: int, leases: dict[str, int]) -> list[str]:
    """Each of ``leases`` that a run of ``longest`` seconds could outlast."""
    return [
        f"{name} is {lease} s, which a run of {longest} s outlasts"
        for name, lease in leases.items()
        if lease <= longest
    ]


def budget_problems(shortest: int, budget: float) -> list[str]:
    """The jobs' time ``budget``, when it is more than half of a run of ``shortest`` seconds."""
    if shortest >= budget * 2:
        return []
    return [f"the jobs' time budget of {budget:g} s is more than half of a run of {shortest} s"]


def test_both_leases_outlast_the_functions_longest_run(config: dict[str, Any]) -> None:
    """A lease that a live run could outlast would let a second worker take its event, or a second run start its
    job, while the first is still working. So the job guard's lease and the default outbox lease are longer than
    the longest the API function may run: its ``maxDuration`` here, or Vercel's generally available maximum
    when none is set. The docstrings of ``outbox`` and ``job_guard`` point here for the length of a lease."""
    _, longest = function_durations(config)
    assert lease_problems(longest, LEASES) == []


def test_a_jobs_time_budget_is_at_most_half_the_functions_shortest_run(config: dict[str, Any]) -> None:
    """A job stops starting work when its budget is spent, so the event or batch it started last has as much time
    again to finish. That needs a run of at least twice the budget, whatever the plan's default duration is."""
    shortest, _ = function_durations(config)
    assert budget_problems(shortest, TIME_BUDGET_SECONDS) == []


@pytest.mark.parametrize(
    ("declared", "problems"),
    [(None, 0), (300, 0), (800, 0), (900, 2), (1800, 2), (60, 1)],
    ids=[
        "unset",
        "default",
        "generally-available-maximum",
        "as-long-as-the-leases",
        "beta-maximum",
        "under-twice-the-budget",
    ],
)
def test_the_checks_follow_the_max_duration_the_file_sets(
    config: dict[str, Any], declared: int | None, problems: int
) -> None:
    """The tests above read ``maxDuration``: a value planted in a copy of the file moves them as it should. The rows
    are written for two leases of 900 s and a budget of 60 s, not for the code's own values, which can change. A run
    as long as a lease does not satisfy it (the lease must be longer), and a run of 60 s leaves a 60 s budget no
    room to finish."""
    changed = copy.deepcopy(config)
    function = changed["services"]["api"]["functions"]["index.py"]
    if declared is None:
        function.pop("maxDuration", None)
    else:
        function["maxDuration"] = declared
    shortest, longest = function_durations(changed)
    leases = {"a lease": 900, "another lease": 900}
    assert len(lease_problems(longest, leases) + budget_problems(shortest, 60)) == problems
