"""The assistant searches the caller's knowledge base as the route does (RAG-08, TEN-03), gets passages marked as
others' text, and no error or result repeats the query it was given."""

from __future__ import annotations

import json
from collections.abc import Callable

import pytest

from app.bootstrap import build_container
from app.kernel.errors import InvalidRequestError, NotConfiguredError, NotFoundError, RateLimitedError
from app.kernel.model_tools import ModelTool
from app.kernel.tenancy import Role
from app.modules.identity.domain import ExternalMembership
from app.modules.rag.domain import KNOWLEDGE_READ
from app.modules.rag.tools import MAX_RESULT_CHARACTERS, SearchKnowledge, build_model_tools
from tests.conftest import Harness, make_settings
from tests.model_tool_rules import assert_result_is_kept_whole
from tests.rag_helpers import add_text, added

pytestmark = pytest.mark.db

ACME = "org_acme"


def the_tool(harness: Harness) -> ModelTool:
    [tool] = [tool for tool in harness.container.model_tools() if tool.name == "search_knowledge"]
    return tool


@pytest.mark.parametrize(
    "settings",
    [
        {"llm_mode": "disabled"},
        # A chat model and no embedding model. The key is a stand-in: offering a tool asks no provider.
        {"llm_mode": "sandbox", "llm_provider": "anthropic", "llm_api_key": "not-a-real-key", "llm_model": "a-model"},
    ],
    ids=["no-model", "no-embedding-model"],
)
def test_without_an_embedding_model_the_assistant_is_offered_no_search(settings: dict[str, object]) -> None:
    def offered(**settings: object) -> list[str]:
        container = build_container(make_settings(**settings))  # connects to nothing
        try:
            return [tool.name for tool in container.model_tools()]
        finally:
            container.close()

    assert "search_knowledge" in offered()
    assert "search_knowledge" not in offered(**settings)


def test_it_is_declared_a_read_of_others_text(harness: Harness) -> None:
    tool = the_tool(harness)

    assert (tool.requirement, tool.untrusted, tool.opens) == (KNOWLEDGE_READ, True, None)


def test_it_finds_the_callers_own_passages_and_no_one_elses(harness: Harness) -> None:
    added(add_text(harness, "user_alice", "Money", "Refunds are paid within fourteen days."))
    added(add_text(harness, "user_bob", "Secrets", "Refunds of the secret project are paid in gold."))
    tool = the_tool(harness)

    result = tool.run(harness.context("user_alice"), SearchKnowledge(query="refunds paid"))

    assert [(p.title, p.text) for p in result.passages] == [("Money", "Refunds are paid within fourteen days.")]
    assert result.documents_waiting_for_reindex == 0


def test_its_documents_are_the_titles_of_the_passages_it_gives_best_first(harness: Harness) -> None:
    """AST-10: what the assistant shows the user beside an answer."""
    added(add_text(harness, "user_alice", "Leave", "Every employee gets twenty eight days of paid leave."))
    added(add_text(harness, "user_alice", "Money", "Refunds are paid within fourteen days of the request."))
    tool = the_tool(harness)

    result = tool.run(harness.context("user_alice"), SearchKnowledge(query="refunds paid within fourteen days"))

    assert tool.documents is not None
    titles = list(tool.documents(result))
    assert titles == [passage.title for passage in result.passages]
    assert titles[0] == "Money"


def test_an_organizations_search_is_of_its_documents(harness: Harness) -> None:
    harness.directory.set("user_alice", [ExternalMembership(ACME, Role.MEMBER)])
    alice = harness.login("user_alice")
    assert harness.client.get(f"/api/v1/orgs/{ACME}/rag/documents", headers=alice).status_code == 200
    added(add_text(harness, "user_alice", "Ours", "The warranty lasts two years.", org=ACME))
    added(add_text(harness, "user_alice", "Mine", "My warranty lasts one year."))

    result = the_tool(harness).run(harness.context("user_alice", ACME), SearchKnowledge(query="warranty"))

    assert [p.title for p in result.passages] == ["Ours"]
    with pytest.raises(NotFoundError):
        harness.context("user_bob", ACME)  # not a member: there is no such context to search in


def test_its_answer_is_bounded_with_everything_around_the_passages(harness: Harness) -> None:
    # Ten passages of three chunks each, with quotes and line breaks that take two characters each in the result.
    long = "\n\n".join(f"Part {n}. " + 'the "warranty"\n' * 120 for n in range(40))
    for n in range(10):
        added(add_text(harness, "user_alice", f"Long {n} " + '"' * 150, f"{n}. {long}"))

    tool = the_tool(harness)
    result = tool.run(harness.context("user_alice"), SearchKnowledge(query="warranty", limit=10))

    # Not all ten fit, and a document whose passage was left out is not named as one the answer came from.
    assert tool.documents is not None
    assert list(tool.documents(result)) == [passage.title for passage in result.passages]
    assert len(result.passages) < 10
    written = result.model_dump_json()  # as the assistant passes it on, which cuts a result at 20,000
    assert 12_000 < len(written) <= MAX_RESULT_CHARACTERS == 18_000
    assert json.loads(written)["documents_waiting_for_reindex"] == 0
    assert_result_is_kept_whole(the_tool(harness), harness.context("user_alice"), {"query": "warranty", "limit": 10})


@pytest.mark.parametrize(
    ("overrides", "error"),
    [({"llm_mode": "disabled"}, NotConfiguredError), ({"rag_searches_per_user_per_minute": 1}, RateLimitedError)],
    ids=["no-model", "over-the-limit"],
)
def test_no_error_repeats_the_query(
    make_harness: Callable[..., Harness], overrides: dict[str, object], error: type[Exception]
) -> None:
    h = make_harness(settings_overrides=overrides)
    h.login("user_alice")
    ctx = h.context("user_alice")
    [tool] = build_model_tools(h.container.rag.service)  # without a model the assistant is not offered it
    args = SearchKnowledge(query="zebra-4481")
    if error is RateLimitedError:
        tool.run(ctx, args)

    with pytest.raises(error) as refused:
        tool.run(ctx, args)

    assert "4481" not in str(refused.value)


def test_it_searches_nothing_when_the_query_is_all_hidden_characters(harness: Harness) -> None:
    with pytest.raises(InvalidRequestError):
        the_tool(harness).run(harness.context("user_alice"), SearchKnowledge(query="\u200b"))
