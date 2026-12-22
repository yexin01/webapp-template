# Recipes

How to combine features, for a coding agent that has never seen this repository. A recipe says what the user gets, which features to keep, what already works together, what is left to write and how to test it. What each feature does is in its guide, which the recipe links; [the index](README.md) lists them all.

- [Chat with your documents](#chat-with-your-documents): `--with assistant,rag`
- [An assistant that searches the web and reads pages](#an-assistant-that-searches-the-web-and-reads-pages): `--with assistant,websearch,scrape`
- [Web pages in a knowledge base](#web-pages-in-a-knowledge-base): `--with rag,scrape`
- [Tell me when this page changes](#tell-me-when-this-page-changes): `--with scrape,notifications`

Each recipe can be read alone, together with [Before a recipe](#before-a-recipe).

## Before a recipe

- **Keep the features** when you create an app: add `--with <names>` to `init-template`, run as in the [quick start](../../README.md#quick-start). What a feature needs comes with it. An app made earlier takes a feature together with everything else that changed in the template ([Take a feature](README.md#take-a-feature)); `pnpm --silent pack:show <name> --summary`, in a clone of this repository, lists what a feature is made of.
- **Apart from Clerk, no account of a provider is needed to try one.** The models, the search, the page reader and the file store each have a mock, and the mock is the default (`LLM_MODE`, `WEBSEARCH_MODE`, `SCRAPE_MODE`, `FILES_MODE`). Run the app as in [setup](../setup.md); signing in needs Clerk.
- **In production** every mode is `live` or `disabled`: `mock` and `sandbox` are refused there, and `live` is refused anywhere else. `sandbox` below means a real provider on your machine or a preview.
- **Tests:** `cd apps/api && uv run pytest --require-db <files>` needs the local PostgreSQL (`pnpm db:up`); the web's are `pnpm --filter web exec vitest run <paths>`. Before you say that something works, follow [AGENTS.md](../../AGENTS.md), "Verify before claiming anything works".
- **The assistant only reads.** A tool that changes something is not a recipe here.

## Chat with your documents

**The user gets** a page to upload files (`/files`), a knowledge base to put them in (`/knowledge`) and a chat that looks in it and answers from what it finds (`/assistant`), naming under each search the documents it found passages in.

**Keep** `--with assistant,rag`. `rag` brings `llm` and `files`.

**Wired already:**

- The assistant has the tools `search_knowledge` (the passages of the workspace it is in that are nearest the question, each with its document's title), `list_files` and `read_file` ([Assistant](assistant.md), [Knowledge base](rag.md), [Files](files.md)).
- A file is read in the background after its upload, and a document added while its file is still being read waits, then goes on by itself.
- Files and documents belong to a person or an organization, and the database enforces it. Conversations belong to one person.
- With `notifications` kept, whoever uploaded a file or added a document is told "A file could not be read" (`files.file_failed`), "A document can be searched" (`rag.document_ready`) and "A document could not be added" (`rag.document_failed`).
- With `outgoing-webhooks` kept, the endpoints are sent `file.ready`, `file.failed`, `file.deleted`, `knowledge.document_ready` and `knowledge.document_failed`, with IDs, and a failure's code ([Outgoing webhooks](outgoing-webhooks.md)).

**Left to write:** your own instructions, in `ASSISTANT_INSTRUCTIONS` (who the app serves, what to help with). The assistant is asked to cite documents by their title, and the chat names, by itself and under the search, the documents it found passages in; the numbered citations `[1]` are those of the Ask box on `/knowledge`.

**For real use:** an embedding model and a chat model ([Knowledge base](rag.md#settings)), a file store ([Files](files.md#set-up-a-store)), and the job `drain-outbox` every minute if your plan allows it: a step that failed waits for it ([Scheduled jobs](../operations.md#scheduled-jobs)).

**Test it.** `apps/api/tests/integration/test_chat_with_documents.py` goes the whole way once, with the mocks: an upload, the knowledge base, a question to the assistant and an answer that names the file, for a person and for an organization, and nothing of it for anyone else. The packs bring their other tests (`apps/api/tests/*/test_rag_*.py`, `test_assistant_*.py`, `test_files_*.py`). In an app that keeps `notifications` and `outgoing-webhooks` too, `apps/api/tests/integration/test_packs_together.py` goes the whole way once, with the mocks: an upload to an organization, the knowledge base, a question to the assistant, the notice, the signed webhook, the tokens counted to the member, and nothing of it for another organization. By hand with the mock: upload a file, add it on `/knowledge`, and ask the assistant "Search the knowledge base for <a word of the file>"; it calls `search_knowledge`, and the mock repeats what the tool returned.

## An assistant that searches the web and reads pages

**The user gets** a chat that looks something up on the web, opens what it found, and answers, showing each step and the addresses it used.

**Keep** `--with assistant,websearch,scrape`.

**Wired already:** the assistant has the tools `web_search` and `read_web_page` ([Web search](websearch.md), [Reading web pages](scrape.md)). Their limits are the user's, as on their own pages. A page is opened only if the user wrote its address, or an earlier result of the conversation held it, so text from outside cannot make the model send away what it read ([which addresses a tool may open](assistant.md#which-addresses-a-tool-may-open)).

**Left to write:** nothing for the chat itself. Choose the search provider first: **the assistant stores what its tools returned, in the conversation, and Brave's and Exa's terms do not allow storing results. Use Tavily (`WEBSEARCH_PROVIDER=tavily`), or get your provider's permission** ([what the terms say](websearch.md#what-the-providers-terms-say-about-keeping-results)). Tell your users that their questions reach the search provider.

**For real use:** `WEBSEARCH_MODE=live` with `WEBSEARCH_API_KEY`, `SCRAPE_MODE=live` (the default `SCRAPE_PROVIDER=direct` needs no key), and a chat model (`LLM_MODE=live`, [Assistant](assistant.md#settings)). On your machine or a preview, `sandbox` in place of `live`.

**Test it.** By hand with the mocks: "Search the web for passkeys" calls `web_search`, and "Open the page https://example.com/article" calls `read_web_page`. The mock calls one tool a question; a test that scripts the model goes through both. Save it as `apps/api/tests/integration/test_recipe_search_and_read.py`:

```python
"""A search, then a page it found, in one answer (docs/features/recipes.md)."""

from __future__ import annotations

import json
from collections.abc import Callable
from uuid import uuid4

import pytest

from tests.conftest import Harness
from tests.llm_fakes import ScriptedChatModel, call, calls, says

pytestmark = pytest.mark.db

FOUND = "https://example.org/questions"  # one of the pages the mock search finds


def test_the_assistant_searches_and_then_reads_a_page_it_found(make_harness: Callable[..., Harness]) -> None:
    model = ScriptedChatModel(
        calls(call("web_search", {"query": "passkeys"}, "1")),
        calls(call("read_web_page", {"url": FOUND}, "2")),
        says("Passkeys are a way to sign in without a password."),
    )
    harness = make_harness(chat_model=model)
    headers = harness.login("user_a")
    conversation = harness.client.post("/api/v1/assistant/conversations", headers=headers).json()["id"]

    answer = harness.client.post(
        f"/api/v1/assistant/conversations/{conversation}/messages",
        json={"id": str(uuid4()), "text": "What are passkeys? Look it up."},
        headers=headers,
    )

    events = [
        json.loads(line.removeprefix("data: ")) for line in answer.text.split("\n\n") if line.startswith("data: ")
    ]
    assert [event["ok"] for event in events if event["type"] == "tool_finished"] == [True, True]
    assert events[-1]["type"] == "completed"
```

## Web pages in a knowledge base

**The user gets** a page's address in the knowledge base like any other document: found by a search, cited by an answer.

**Keep** `--with rag,scrape` (`rag` brings `llm` and `files`).

**Wired already:** `/knowledge` adds a web page by its address, and so does `POST /api/v1/rag/pages` with `{"url": "https://..."}` ([Knowledge base](rag.md#http)). The page is fetched under the protections and limits of [page reading](scrape.md): no request to your own network, `robots.txt`, the user's pages a minute. A page that shows almost nothing without scripts, or holds no text, is refused.

**Left to write:** a whole site. `ScrapeService.list_pages(ctx, url)` gives the addresses a site names, and `KnowledgeService.add_page(ctx, url)` adds one. Each waits for the site and counts against the user's pages a minute, so add them from a job or a `slow=True` outbox handler, a few at a time, never in the request. That works for a person's own knowledge base, whose context a job can build from the user alone. For an organization's it needs the member's role as it is now, read from the membership, and nothing offers that outside a request today ([Assistant](assistant.md#from-another-module-or-a-job), "From another module, or a job"): never build an organization's context with a role you chose yourself, as that passes the permission checks for somebody who may have been removed. A page added again with the same text is found, not added twice; a changed page is added as a new document, so delete the old one. Nothing reads a page again by itself: to do it on a schedule, start from [the worked example](worked-example.md).

**Test it.** `apps/api/tests/integration/test_rag_*.py` hold the cases of a page added by its address. By hand with the mocks: add `https://example.com/article` on `/knowledge`, then search for a word of the article.

## Tell me when this page changes

A worked example with all its code, on [a page of its own](worked-example.md): a user gives the address of a page, a job reads it once a day, and a notice says when its text has changed. It is a module with a table of its own, a job, the `ScrapeService` and a notice. Read it when you write your first module with a job or an outbox handler of its own, or one that reads pages on a schedule.
