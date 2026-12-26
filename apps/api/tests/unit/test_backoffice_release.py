"""Which migration files a deployment carries: a checkout has them, a deployed bundle has none."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from app.modules.backoffice.adapters import CheckoutMigrations

API_DIR = Path(__file__).resolve().parents[2]


def test_a_checkout_has_its_migration_files() -> None:
    versions = CheckoutMigrations().versions()
    assert versions is not None
    assert versions == sorted(versions)
    assert "20261226000400" in versions


def test_a_deployed_bundle_has_none_and_says_so_without_failing(tmp_path: Path) -> None:
    """A bundle holds only the API package (DEC-001), so the console has nothing to compare what is applied with."""
    task = tmp_path / "var" / "task"
    shutil.copytree(API_DIR / "app", task / "app", ignore=shutil.ignore_patterns("__pycache__"))
    probe = (
        "from app.modules.backoffice.adapters import CheckoutMigrations\n"
        f"assert __import__('app').__file__.startswith({str(task)!r})\n"
        "print(CheckoutMigrations().versions())\n"
    )
    done = subprocess.run(  # noqa: S603 (fixed interpreter and script)
        [sys.executable, "-c", probe],
        cwd=task,
        env={"PATH": os.environ.get("PATH", ""), "PYTHONDONTWRITEBYTECODE": "1"},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stderr[-3000:]
    assert done.stdout.strip() == "None"
