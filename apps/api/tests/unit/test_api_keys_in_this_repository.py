"""An API key beside the rest of this repository (KEY-02, KEY-06): no provider's key is taken for one, a key in a
log line is taken out, and a key's name follows the rule a project's name does."""

from __future__ import annotations

import logging
import re
import tomllib
from typing import Any

import pytest

from app.kernel.errors import InvalidRequestError
from app.kernel.infrastructure.migrations import repository_file
from app.kernel.infrastructure.redaction import REDACTED, redact_text
from app.modules.api_keys.domain import MAX_SCOPE_LENGTH, PREFIX, clean_name, new_key
from app.modules.projects.domain import clean_name as project_name


def a_key(seed: int = 0) -> str:
    return new_key(lambda n: bytes([seed]) * n)


def test_a_key_can_name_every_permission_the_generator_can_make() -> None:
    """``pnpm new:module`` takes an entity of as many characters as its own rule says, and in a permission each capital
    after the first adds a "_". The webhooks' event names hold entities shorter, so an app without that pack can have a
    permission the key form offers and the API refuses: a key that asks for all its maker may was answered 422."""
    script = repository_file("scripts", "new-module.mjs").read_text(encoding="utf-8")
    rule = re.search(r"\[A-Za-z0-9\]\{1,(\d+)\}\$/\.test\(Entity\)", script)
    assert rule, "the generator's rule for an entity was not found"
    longest = "_".join("a" * (int(rule[1]) + 1)) + ":delete"

    assert len(longest) <= MAX_SCOPE_LENGTH


def test_the_shape_is_no_provider_key_of_this_repository_and_the_logs_redact_it() -> None:
    """The prefix shares no start with a provider's, so no rule takes one for the other, and a key in a log line is
    taken out (KEY-02). The providers' are read from the repository's own secret-scan rules, beside the prefixes that
    the scanner's default rules know."""
    rules = tomllib.loads(repository_file(".gitleaks.toml").read_text(encoding="utf-8"))["rules"]
    providers = [word for rule in rules if rule["id"] != "template-user-api-key" for word in rule["keywords"]]
    assert providers
    for other in [*providers, "sk_", "pk_", "rk_", "sk-"]:
        assert not PREFIX.startswith(other)
        assert not other.startswith(PREFIX)
    key = a_key(9)
    for text in (key, f"Authorization: {key}", f"x={key};", f"({key})", f"prefix {key} suffix"):
        assert key not in redact_text(text)
        assert REDACTED in redact_text(text)
    # A key cut short, as a truncated log line would hold it, is taken out too.
    assert key[:30] not in redact_text(f"token {key[:30]}")
    # The identifying start a list shows is not a secret.
    assert redact_text(f"key {key[:8]}…") == f"key {key[:8]}…"


def test_the_logs_redact_a_key_under_any_name(caplog: pytest.LogCaptureFixture) -> None:
    from app.kernel.infrastructure.observability import JsonFormatter

    key = a_key(11)
    record = logging.LogRecord("x", logging.INFO, "x", 1, "used %s", (key,), None)
    record.detail = key  # type: ignore[attr-defined]
    assert key not in JsonFormatter().format(record)


# -- Names ----------------------------------------------------------------------------------------------------------------

NAMES = [
    "ci",
    "  ci  ",
    "Nightly export (prod)",
    "名前",
    "a\u200dz",  # a zero-width joiner stays
    "x" * 120,
    "x" * 121,
    "",
    "   ",
    "a\nb",
    "a\tb",
    "a\x00b",
    "a\x7fb",
    "a\x85b",
    "a\u202eb",
    "a\u200bb",
    "a\u00adb",
    "a\ufeffb",
    "a\u2028b",
    "\u3164",  # a Hangul filler: nothing to see
    "\u0301",  # a mark alone
    "\u2800",
]


@pytest.mark.parametrize("name", NAMES, ids=repr)
def test_a_key_name_follows_the_rule_of_a_project_name(name: str) -> None:
    """Refused, not cleaned: the same names pass and fail as for a project (projects/domain.py)."""

    def outcome(rule: Any) -> tuple[str, str]:
        try:
            return "stored", rule(name)
        except InvalidRequestError:
            return "refused", ""

    assert outcome(clean_name) == outcome(project_name)
