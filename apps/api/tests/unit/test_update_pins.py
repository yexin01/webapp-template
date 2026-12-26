"""Dependabot proposes updates of the container images it cannot read where they are used (SEC-04, SEC-05).

The gitleaks image of the pre-commit hook (whose version CI installs as a release) and the Supabase image of
`pnpm test:supabase` live in a shell script, a workflow and a Node script, which Dependabot does not read.
scripts/pins/Dockerfile repeats them as FROM lines for its `docker` ecosystem. These tests keep every copy equal
to that file, so a Dependabot pull request that bumps it fails until the copies move with it.
"""

from __future__ import annotations

import re
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[4]
PIN_FILE = REPO_ROOT / "scripts" / "pins" / "Dockerfile"
FROM_LINE = re.compile(
    r"FROM (?P<image>(?P<name>[a-z0-9][a-z0-9./-]*):(?P<tag>[\w][\w.-]*)(?:@sha256:(?P<digest>[0-9a-f]{64}))?)"
)
GITLEAKS = "zricethezav/gitleaks"
SUPABASE = "ghcr.io/supabase/postgres"


def pins() -> dict[str, re.Match[str]]:
    """The FROM lines of the pin file, by image name."""
    found: dict[str, re.Match[str]] = {}
    for number, line in enumerate(PIN_FILE.read_text().splitlines(), start=1):
        if not line.strip() or line.startswith("#"):
            continue
        match = FROM_LINE.fullmatch(line)
        assert match, f"scripts/pins/Dockerfile:{number} is not a FROM line with a tag: the file is never built"
        assert match["name"] not in found, f"{match['name']} is pinned twice"
        found[match["name"]] = match
    return found


def test_the_pin_file_holds_exactly_the_images_it_mirrors() -> None:
    assert set(pins()) == {GITLEAKS, SUPABASE}


def test_the_hook_runs_the_pinned_gitleaks_image() -> None:
    gitleaks = pins()[GITLEAKS]
    assert gitleaks["digest"], "the gitleaks image must be pinned by digest, as the hook runs it"
    hook = (REPO_ROOT / "scripts" / "git-hooks" / "pre-commit").read_text()
    assert re.findall(r'^GITLEAKS_IMAGE="([^"]*)"$', hook, flags=re.MULTILINE) == [gitleaks["image"]]


def test_ci_installs_the_pinned_gitleaks_version() -> None:
    tag = pins()[GITLEAKS]["tag"]
    workflow: dict[str, Any] = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text())
    assert f"v{workflow['jobs']['secrets']['env']['GITLEAKS_VERSION']}" == tag


def test_the_supabase_check_runs_the_pinned_image() -> None:
    supabase = pins()[SUPABASE]
    assert supabase["digest"], "the image comes from either of two registries: only a digest makes it one image"
    script = (REPO_ROOT / "scripts" / "test-supabase-image.mjs").read_text()
    defaults = re.findall(r'process\.env\.SUPABASE_POSTGRES_IMAGE \|\| "([^"]*)"', script)
    assert defaults == [supabase["image"]]


def dependabot_updates() -> list[dict[str, Any]]:
    config: dict[str, Any] = yaml.safe_load((REPO_ROOT / ".github" / "dependabot.yml").read_text())
    updates: list[dict[str, Any]] = config["updates"]
    return updates


def pin_file_updates() -> list[dict[str, Any]]:
    """The entries of dependabot.yml that read the pin file."""
    return [
        entry
        for entry in dependabot_updates()
        if entry["package-ecosystem"] == "docker" and entry["directory"] == "/scripts/pins"
    ]


def test_no_entry_but_the_actions_reads_a_folder_under_dot_github() -> None:
    """GitHub refused the pull request of each run that found an update while the pin file was there ("The request
    contains invalid or unauthorized changes"), as other projects report for every ecosystem but this one."""
    refused = [
        f"{entry['package-ecosystem']}: {folder}"
        for entry in dependabot_updates()
        for folder in [entry.get("directory", ""), *entry.get("directories", [])]
        if entry["package-ecosystem"] != "github-actions" and folder.strip("/").split("/")[0] == ".github"
    ]
    assert refused == []


def test_dependabot_reads_the_pin_file() -> None:
    entries = pin_file_updates()
    assert len(entries) == 1
    assert entries[0]["schedule"]["interval"] in {"daily", "weekly", "monthly"}


def test_dependabot_proposes_no_major_of_supabases_image_and_every_gitleaks_update() -> None:
    """A major of Supabase's PostgreSQL moves by hand with the CI service images: its data directory does not carry
    over. Its minors and patches, and every gitleaks release, are proposed."""
    (entry,) = pin_file_updates()
    rules = entry.get("ignore", [])
    supabase = [rule for rule in rules if fnmatchcase(SUPABASE, rule["dependency-name"])]
    assert [rule.get("update-types") for rule in supabase] == [["version-update:semver-major"]]
    assert not [rule for rule in rules if fnmatchcase(GITLEAKS, rule["dependency-name"])]
