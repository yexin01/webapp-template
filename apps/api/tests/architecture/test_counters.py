"""A counter that two places count in is named in one (SEC-09): changed in one of them only, a user would get a second
allowance."""

from __future__ import annotations

from pathlib import Path

import app


def test_a_users_writes_are_counted_under_a_name_and_a_window_given_once() -> None:
    root = Path(app.__file__).parent
    naming = [p.relative_to(root).as_posix() for p in sorted(root.rglob("*.py")) if "writes:user:" in p.read_text()]

    assert naming == ["kernel/application/rate_limit.py"]
