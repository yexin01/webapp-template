"""The assistant searches the caller's knowledge base as the route does (RAG-08, TEN-03), gets passages marked as
others' text, and no error or result repeats the query it was given."""

from __future__ import annotations

from collections.abc import Callable

import pytest

from app.kernel.errors import InvalidRequestError, NotConfiguredError, NotFoundError, RateLimitedError
from app.kernel.model_tools import ModelTool
from app.kernel.tenancy import Role
from app.modules.identity.domain import ExternalMembership
from app.modules.rag.domain import KNOWLEDGE_READ, MAX_PASSAGE_CHARACTERS
from app.modules.rag.tools import SearchKnowledge
from tests.conftest import Harness
from tests.rag_helpers import add_text, added

pytestmark = pytest.mark.db

ACME = "org_acme"


def the_tool(harness: Harness) -> ModelTool:
    [tool] = [tool for tool in harness.container.model_tools() if tool.name == "search_knowledge"]
    return tool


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


def test_its_answer_is_bounded(harness: Harness) -> None:
    long = "\n\n".join(f"Part {n}. " + "warranty " * 180 for n in range(40))
    added(add_text(harness, "user_alice", "Long", long))

    result = the_tool(harness).run(harness.context("user_alice"), SearchKnowledge(query="warranty", limit=10))

    assert result.passages
    assert sum(len(p.text) for p in result.passages) <= MAX_PASSAGE_CHARACTERS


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
    tool = the_tool(h)
    args = SearchKnowledge(query="zebra-4481")
    if error is RateLimitedError:
        tool.run(ctx, args)

    with pytest.raises(error) as refused:
        tool.run(ctx, args)

    assert "4481" not in str(refused.value)


def test_it_searches_nothing_when_the_query_is_all_hidden_characters(harness: Harness) -> None:
    with pytest.raises(InvalidRequestError):
        the_tool(harness).run(harness.context("user_alice"), SearchKnowledge(query="\u200b"))
