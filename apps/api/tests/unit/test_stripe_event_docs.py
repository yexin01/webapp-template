"""The Stripe events the docs tell an owner to subscribe to are the events billing acts on (BILL-12).

Stripe sends only the events the owner subscribes to. An event billing handles but the docs leave out never arrives, so
the subscription change it describes never reaches the database. An event the docs list but billing ignores is noise:
it is acknowledged and recorded as ignored. The docs give the list on one line, "Events (N): `a`, `b`.", and this
test reads that line.
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

import pytest

from app.modules.billing.service import SYNC_EVENT_TYPES

DOCS_FILE = "docs/integrations.md"
INTEGRATIONS = Path(__file__).resolve().parents[4] / DOCS_FILE
# The list is the run of backticked names after the count. It ends at the first thing that is not one, so the words
# (and the other code spans) that follow it on the line are not read as events.
EVENT_LIST = re.compile(r"Events \((?P<count>\d+)\):(?P<names>(?:\s*`[^`\s]+`,?)+)")


def documented_events(text: str) -> tuple[int, list[str]]:
    """The count the docs state, and the events they list."""
    found = list(EVENT_LIST.finditer(text))
    assert len(found) == 1, (
        f"{DOCS_FILE} must have exactly one list written 'Events (N): `event`, `event`.', found {len(found)}: "
        "this test reads the Stripe events from it"
    )
    return int(found[0]["count"]), re.findall(r"`([^`]+)`", found[0]["names"])


def differences(listed: list[str], synced: frozenset[str]) -> list[str]:
    """Each way the docs' list differs from the events billing syncs on, by name. Empty when they agree."""
    problems = []
    if missing := sorted(synced - set(listed)):
        problems.append(
            f"billing syncs on {missing}, which the docs do not list: an owner who follows them never subscribes"
        )
    if extra := sorted(set(listed) - synced):
        problems.append(f"the docs list {extra}, which billing ignores")
    if repeated := sorted(name for name, times in Counter(listed).items() if times > 1):
        problems.append(f"the docs list {repeated} more than once")
    return problems


def test_the_docs_list_exactly_the_events_billing_syncs_on() -> None:
    _, listed = documented_events(INTEGRATIONS.read_text())
    problems = differences(listed, SYNC_EVENT_TYPES)
    assert not problems, f"{DOCS_FILE} and SYNC_EVENT_TYPES disagree: " + "; ".join(problems)


def test_the_count_in_the_docs_is_the_number_of_events_listed_and_synced() -> None:
    count, listed = documented_events(INTEGRATIONS.read_text())
    assert count == len(listed) == len(SYNC_EVENT_TYPES), (
        f"the docs say Events ({count}) and list {len(listed)}; billing syncs on {len(SYNC_EVENT_TYPES)}"
    )


def test_a_difference_is_reported_by_event_name() -> None:
    """The control for the two tests above: each way the docs can be wrong is found, and named."""
    # The count is the number the docs state, not the number they list; the list stops at the full stop.
    text = (
        "Events (5): `a.created`, `a.deleted`, `a.deleted`. Put the secret in `WEBHOOK_SECRET`.\n- also `b.created`\n"
    )
    count, listed = documented_events(text)
    assert (count, listed) == (5, ["a.created", "a.deleted", "a.deleted"])

    missing, extra, repeated = differences(listed, frozenset({"a.created", "a.updated"}))
    assert "['a.updated']" in missing
    assert "['a.deleted']" in extra
    assert "['a.deleted']" in repeated
    assert differences(["a.updated", "a.created"], frozenset({"a.created", "a.updated"})) == []


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("Events: `a.created`, `a.deleted`.", 0),
        ("Events (2):\n- `a.created`\n- `a.deleted`\n", 0),
        ("Events (1): `a.created`. More: Events (1): `b.created`.", 2),
    ],
)
def test_a_list_that_is_not_found_once_fails_instead_of_passing_on_nothing(text: str, found: int) -> None:
    with pytest.raises(AssertionError, match=f"found {found}:"):
        documented_events(text)
