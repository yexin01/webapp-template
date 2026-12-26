"""A user's conversations, as the search over the application's rows finds them by title (FIND-02, FIND-04, T-32):
the rules of ``tests/search_source_rules.py``, against PostgreSQL as the runtime role under forced row-level
security. A conversation is its user's alone, in an organization too. This file leaves with the assistant, and with
the search."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import uuid4

import pytest

from app.modules.assistant.adapters import PgConversationRepository
from app.modules.llm.api import ToolResult
from tests.conftest import Harness
from tests.llm_fakes import ScriptedChatModel, call, calls, says
from tests.search_source_rules import (
    Rows,
    assert_a_deleted_row_is_not_found,
    assert_each_guard_holds_alone,
    assert_found_only_in_its_context,
    assert_matches_titles_the_one_way,
    assert_not_found_after_leaving,
    assert_read_with_the_permission_of_the_list,
    assert_reads_as_the_caller_read_only_within_two_seconds,
    assert_the_best_hits_come_first,
)

pytestmark = pytest.mark.db


def _conversations(org: str | None) -> str:
    return "/api/v1/assistant/conversations" if org is None else f"/api/v1/orgs/{org}/assistant/conversations"


def add_conversation(harness: Harness, user: str, org: str | None, title: str) -> str:
    headers = harness.login(user)
    started = harness.client.post(_conversations(org), headers=headers)
    assert started.status_code == 201, started.text
    conversation = str(started.json()["id"])
    # A conversation takes its title from the first line of its first message.
    message = {"id": str(uuid4()), "text": title}
    sent = harness.client.post(f"{_conversations(org)}/{conversation}/messages", json=message, headers=headers)
    assert sent.status_code == 200, sent.text
    return conversation


def remove_conversation(harness: Harness, user: str, org: str | None, conversation: str) -> None:
    path = f"{_conversations(org)}/{conversation}"
    assert harness.client.delete(path, headers=harness.login(user)).status_code == 204


ROWS = Rows(
    kind="conversations",
    page="/assistant",
    listed="GET /api/v1/assistant/conversations",
    table="app.assistant_conversations",
    add=add_conversation,
    remove=remove_conversation,
    repository=PgConversationRepository,
    private=True,
)


def test_a_conversation_is_found_only_by_its_user_in_the_context_it_belongs_to(harness: Harness) -> None:
    """FIND-02, T-32: not another user's, also of the same organization, and not another organization's of the
    same user."""
    assert_found_only_in_its_context(harness, ROWS)


def test_conversations_are_read_with_the_permission_of_their_list(harness: Harness) -> None:
    """FIND-01, FIND-02: a caller who may not list conversations has no group of them."""
    assert_read_with_the_permission_of_the_list(harness, ROWS)


def test_a_conversation_of_an_organization_the_user_left_is_not_found(harness: Harness) -> None:
    """FIND-02, TEN-05: also for a request that still holds the context of the membership that ended."""
    assert_not_found_after_leaving(harness, ROWS)


def test_a_deleted_conversation_is_not_found(harness: Harness) -> None:
    """FIND-02: a row deleted between the search and the click."""
    assert_a_deleted_row_is_not_found(harness, ROWS)


def test_the_callers_predicate_and_the_tables_policy_each_hold_alone(harness: Harness) -> None:
    """FIND-02, DB-06: two guards, each proven without the other."""
    assert_each_guard_holds_alone(harness, ROWS)


def test_titles_are_matched_by_the_kernels_one_function(harness: Harness) -> None:
    """FIND-04: every word, any letter case, and ``%``, ``_`` and the backslash are text."""
    assert_matches_titles_the_one_way(harness, ROWS)


def test_titles_that_begin_with_the_query_come_first_then_the_newest(harness: Harness) -> None:
    """FIND-04."""
    assert_the_best_hits_come_first(harness, ROWS)


def test_the_read_is_the_callers_read_only_and_ends_within_two_seconds(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """FIND-02, FIND-05: one transaction as the runtime role, with the caller's context."""
    assert_reads_as_the_caller_read_only_within_two_seconds(harness, ROWS, monkeypatch)


def test_the_assistant_searches_the_app_for_the_user_of_the_run(make_harness: Callable[..., Harness]) -> None:
    """FIND-06, AST-04: ``search_app`` inside a run, with the run's user and context. The model gets what that user
    may read, wrapped as data somebody else wrote, and the conversation it is asked in can be found afterwards."""
    model = ScriptedChatModel(calls(call("search_app", {"query": "road"})), says("You have one."))
    harness: Harness = make_harness(None, chat_model=model)
    for user, name in (("user_alice", "Roadmap 2027"), ("user_bob", "Roadmap of Bob")):
        created = harness.client.post("/api/v1/projects", json={"name": name}, headers=harness.login(user))
        assert created.status_code == 201, created.text

    conversation = add_conversation(harness, "user_alice", None, "Which road do we take?")

    [results] = [
        [part for message in request.messages for part in message.parts if isinstance(part, ToolResult)]
        for request in model.requests[1:]
    ]
    [result] = results
    assert result.content.startswith("<tool-data boundary=")
    assert "Roadmap 2027" in result.content
    assert "Roadmap of Bob" not in result.content
    # The run named the conversation after its first message: the search finds it, for its user only.
    found: Any = harness.client.post(
        "/api/v1/search", json={"query": "road", "kinds": ["conversations"]}, headers=harness.login("user_alice")
    ).json()
    assert [(hit["id"], hit["title"]) for hit in found["groups"][0]["hits"]] == [
        (conversation, "Which road do we take?")
    ]
