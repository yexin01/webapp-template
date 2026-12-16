"""pnpm, which installs the web app's dependencies, runs as one release everywhere and adds no dependency version
younger than 15 days to the lockfile (SEC-04).

package.json's "packageManager" names the release: CI's pnpm/action-setup installs it, and .npmrc makes an older pnpm
on a laptop (9.7 or later) hand every command over to it. pnpm-workspace.yaml sets the release-age limit, which pnpm
has from 10.16 on, and Dependabot waits as long before it proposes a version.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[4]
MINUTES_PER_DAY = 24 * 60
RELEASE_AGE_DAYS = 15
# The first pnpm release that has minimumReleaseAge.
RELEASE_AGE_SINCE = (10, 16, 0)
# One version of one package, such as "@scope/name@1.2.3".
ONE_VERSION = re.compile(r"(?:@[\w.-]+/)?[\w.-]+@\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?")
# pnpm installed by a workflow step other than pnpm/action-setup.
OTHER_PNPM = re.compile(r"corepack|npm (?:i|install) (?:-g|--global) pnpm|pnpm@\d")


def read_yaml(path: Path) -> dict[str, Any]:
    parsed: dict[str, Any] = yaml.safe_load(path.read_text())
    return parsed


def release_age_minutes() -> int:
    limit: int = read_yaml(REPO_ROOT / "pnpm-workspace.yaml").get("minimumReleaseAge", 0)
    return limit


def test_package_json_names_one_pnpm_release_that_has_the_release_age_limit() -> None:
    manifest: dict[str, Any] = json.loads((REPO_ROOT / "package.json").read_text())
    match = re.fullmatch(r"pnpm@(\d+)\.(\d+)\.(\d+)", manifest.get("packageManager", ""))
    assert match, 'packageManager must name one pnpm release, such as "pnpm@10.34.9": CI installs exactly that'
    assert tuple(int(part) for part in match.groups()) >= RELEASE_AGE_SINCE


def test_pnpm_is_set_to_refuse_a_version_younger_than_15_days() -> None:
    """The setting, not the lockfile: pnpm checks a version when it adds it to pnpm-lock.yaml, which holds no
    publication dates, so no test without the registry can check the versions already in it. An exception names one
    version and is recorded as a decision: a package name or a pattern would let each new version of the package in
    on the day it is published."""
    assert release_age_minutes() >= RELEASE_AGE_DAYS * MINUTES_PER_DAY
    excepted = read_yaml(REPO_ROOT / "pnpm-workspace.yaml").get("minimumReleaseAgeExclude") or []
    for entry in excepted:
        assert ONE_VERSION.fullmatch(entry), f"minimumReleaseAgeExclude: {entry!r} is not one version (name@1.2.3)"


def test_ci_installs_the_release_that_package_json_names() -> None:
    """pnpm/action-setup reads packageManager when it is given no version. A version there, or pnpm installed another
    way, would be a second pin: CI could pass with another pnpm than a laptop runs."""
    setups = 0
    for workflow in sorted((REPO_ROOT / ".github" / "workflows").glob("*.y*ml")):
        for job_name, job in read_yaml(workflow).get("jobs", {}).items():
            for step in job.get("steps", []):
                where = f"{workflow.name}, job {job_name}"
                if str(step.get("uses", "")).startswith("pnpm/action-setup@"):
                    setups += 1
                    assert "version" not in (step.get("with") or {}), f"{where}: pnpm/action-setup is given a version"
                assert not OTHER_PNPM.search(str(step.get("run", ""))), f"{where}: a step installs pnpm itself"
    assert setups, "no workflow sets up pnpm"


def test_dependabot_waits_as_long_as_pnpm_before_it_proposes_a_version() -> None:
    """Dependabot's cooldown counts days, pnpm's limit minutes. An include or exclude list would leave packages out of
    the wait, and their pull requests would fail to install."""
    config = read_yaml(REPO_ROOT / ".github" / "dependabot.yml")
    npm = [entry for entry in config["updates"] if entry["package-ecosystem"] == "npm"]
    assert npm, "dependabot.yml has no npm entry"
    for entry in npm:
        cooldown: dict[str, Any] = entry.get("cooldown") or {}
        days = {key: value for key, value in cooldown.items() if key.endswith("-days")}
        assert "default-days" in days, "the npm entry of dependabot.yml has no cooldown"
        assert all(value * MINUTES_PER_DAY >= release_age_minutes() for value in days.values()), days
        assert not cooldown.get("include"), "cooldown.include leaves every package it does not name out of the wait"
        assert not cooldown.get("exclude"), "cooldown.exclude leaves the packages it names out of the wait"


def test_an_older_pnpm_hands_every_command_to_the_pinned_release() -> None:
    """pnpm 10 switches to the packageManager release by default, pnpm 9.7 and later with this setting. Without it, a
    laptop with pnpm 9 would install without the release-age limit."""
    settings = [line.strip() for line in (REPO_ROOT / ".npmrc").read_text().splitlines()]
    assert "manage-package-manager-versions=true" in settings
