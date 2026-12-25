"""The knowledge base over HTTP (RAG-01 to RAG-08): what is added, what a search and an answer give, whose they are, and
what the limits refuse."""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import replace  # pack:scrape
from typing import Any
from uuid import uuid4

import pytest
from httpx import Response  # pack:scrape

from app.kernel.tenancy import Role
from app.kernel.text import shows_something
from app.modules.identity.domain import ExternalMembership
from app.modules.scrape.adapters import mock as mock_reader  # pack:scrape
from app.modules.scrape.service import ScrapeService  # pack:scrape
from tests.conftest import Harness, superuser_query
from tests.llm_fakes import ScriptedChatModel, says
from tests.rag_helpers import (
    DOCUMENTS,
    Embedder,
    add_file,
    add_text,
    added,
    ask,
    document,
    found,
    passages,
    search,
    upload,
)

pytestmark = pytest.mark.db

HANDBOOK = "Refunds are paid within fourteen days of the request.\n\nHolidays are booked in the calendar."


def test_a_text_is_added_processed_found_and_cited(make_harness: Callable[..., Harness]) -> None:
    model = ScriptedChatModel(says("Within fourteen days [1]."))
    h = make_harness(chat_model=model)

    r = add_text(h, "user_alice", "Handbook", HANDBOOK)
    assert r.status_code == 201, r.text
    assert r.json()["already_added"] is False
    created = r.json()["document"]
    assert (created["source"], created["title"], created["status"], created["passage_count"]) == (
        "text",
        "Handbook",
        "processing",
        None,
    )

    ready = document(h, "user_alice", created["id"])  # the outbox ran after the response
    assert (ready["status"], ready["code"], ready["passage_count"], ready["embedded_count"]) == ("ready", None, 1, 1)
    assert ready["ready_at"] is not None

    r = search(h, "user_alice", "when are refunds paid?")
    assert r.status_code == 200, r.text
    [passage] = r.json()["passages"]
    assert (passage["document_id"], passage["title"], passage["label"], passage["text"]) == (
        created["id"],
        "Handbook",
        "",
        HANDBOOK,
    )
    assert passage["score"] > 0
    assert r.json()["waiting_for_reindex"] == 0

    r = ask(h, "user_alice", "When are refunds paid?")
    assert r.status_code == 200, r.text
    answer = r.json()
    assert (answer["text"], answer["found"], answer["cut"]) == ("Within fourteen days [1].", True, False)
    assert [c["number"] for c in answer["citations"]] == [1]
    assert answer["citations"][0]["passage"]["text"] == HANDBOOK


def test_a_file_is_added_with_the_label_of_each_place(harness: Harness) -> None:
    content = b"# Refunds\nPaid within fourteen days.\n\n# Holidays\nBooked in the calendar."
    file_id = upload(harness, "user_alice", "handbook.md", content, media_type="text/markdown")
    # An upload alone adds nothing to the knowledge base (RAG-02): a person adds it.
    assert superuser_query(harness.database_url, "SELECT count(*) FROM app.rag_documents") == [(0,)]

    document_id = added(add_file(harness, "user_alice", file_id))

    ready = document(harness, "user_alice", document_id)
    assert (ready["source"], ready["title"], ready["file_id"], ready["status"]) == (
        "file",
        "handbook.md",
        file_id,
        "ready",
    )
    r = search(harness, "user_alice", "refunds")
    assert [p["label"] for p in r.json()["passages"]][:1] != [""]
    assert any("fourteen days" in text for text in found(harness, "user_alice", "refunds"))


def test_the_list_says_what_may_be_done_and_pages(harness: Harness) -> None:
    first = added(add_text(harness, "user_alice", "First", "One."))
    second = added(add_text(harness, "user_alice", "Second", "Two."))

    r = harness.client.get(f"{DOCUMENTS}?limit=1", headers=harness.login("user_alice"))
    assert r.status_code == 200, r.text
    assert [d["id"] for d in r.json()["items"]] == [second]
    assert r.json()["can"] == {"add": True, "delete": True}
    assert (r.json()["available"], r.json()["answers"]) == (True, True)
    cursor = r.json()["next_cursor"]

    r = harness.client.get(f"{DOCUMENTS}?limit=5&cursor={cursor}", headers=harness.login("user_alice"))
    assert [d["id"] for d in r.json()["items"]] == [first]
    assert r.json()["next_cursor"] is None
    bad = harness.client.get(f"{DOCUMENTS}?cursor=nonsense", headers=harness.login("user_alice"))
    assert bad.status_code == 400


# -- What is added -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"title": "No text"},
        {"text": "No title"},
        {"title": "Both", "text": "x", "file_id": "00000000-0000-4000-8000-000000000001"},
        {"title": "x", "file_id": "00000000-0000-4000-8000-000000000001"},
        {"title": "x", "text": "a\x00b"},
        {"title": "x", "text": "y" * 200_001},
    ],
)
def test_a_document_is_one_file_or_a_title_and_a_text(harness: Harness, body: dict[str, str]) -> None:
    r = harness.client.post(DOCUMENTS, json=body, headers=harness.login("user_alice"))
    assert r.status_code == 422, r.text


# Text that nothing is seen of: what ``kernel.text.visible`` takes out, and what it keeps for the letters that need it (a
# joiner, a mark of direction, the blank braille pattern, an accent with no letter).
UNSEEN = {
    "removed": "\u200b\u2063\u00ad",
    "joiner": "\u200d",
    "non-joiner": "\u200c",
    "direction-marks": "\u200e\n\n\u200f",
    "blank-braille": "\u2800",
    "accent-alone": "\u0301",
    "several": "\u200d\n\n\u0301 \u2800",
}


@pytest.mark.parametrize(
    ("title", "text"),
    [*(("x", text) for text in UNSEEN.values()), ("\u200b", "Some words."), ("\u200d", "Some words.")],
    ids=[*UNSEEN, "title-removed", "title-joiner"],
)
def test_text_nobody_can_see_is_no_text(make_harness: Callable[..., Harness], title: str, text: str) -> None:
    embedder = Embedder()
    h = make_harness(embedding_model=embedder)

    r = add_text(h, "user_alice", title, text)

    assert (r.status_code, r.json().get("code")) == (400, "INVALID_REQUEST"), r.text
    assert superuser_query(h.database_url, "SELECT count(*) FROM app.rag_documents") == [(0,)]
    assert embedder.batches == []


def test_no_passage_of_a_document_is_one_that_nothing_is_seen_of(make_harness: Callable[..., Harness]) -> None:
    """RAG-04: a long run of blank paragraphs between two that say something is embedded and paid for by no one."""
    embedder = Embedder()
    h = make_harness(embedding_model=embedder)
    text = "Refunds take 14 days.\n\n" + "\u200d\n\n" * 3_000 + "Parcels arrive on Friday."

    document_id = added(add_text(h, "user_alice", "Handbook", text))

    assert document(h, "user_alice", document_id)["status"] == "ready"
    sent = [passage.split("\n\n", 1)[1] for passage in embedder.embedded_passages()]  # without the line about it
    assert [shows_something(passage) for passage in sent] == [True, True]
    assert [text for _, text, _ in passages(h, document_id)] == sent


def test_the_same_text_twice_is_one_document(make_harness: Callable[..., Harness]) -> None:
    embedder = Embedder()
    h = make_harness(embedding_model=embedder)
    first = added(add_text(h, "user_alice", "Handbook", HANDBOOK))

    r = add_text(h, "user_alice", "The handbook again", f"  {HANDBOOK}\n\n\n")

    assert r.status_code == 201, r.text
    assert (r.json()["already_added"], r.json()["document"]["id"], r.json()["document"]["title"]) == (
        True,
        first,
        "Handbook",
    )
    assert len(embedder.embedded_passages()) == 1  # nothing was paid for twice
    assert superuser_query(h.database_url, "SELECT count(*) FROM app.rag_documents") == [(1,)]


def test_the_same_text_added_twice_at_once_is_one_document(harness: Harness) -> None:
    harness.login("user_alice")
    start = threading.Barrier(4)
    answers: list[tuple[int, str, bool]] = []

    def add() -> None:
        start.wait(timeout=10)
        r = add_text(harness, "user_alice", "Handbook", HANDBOOK)
        answers.append((r.status_code, r.json()["document"]["id"], r.json()["already_added"]))

    threads = [threading.Thread(target=add) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)

    assert len(answers) == 4
    assert {status for status, _, _ in answers} == {201}
    assert len({document_id for _, document_id, _ in answers}) == 1
    assert sorted(already for _, _, already in answers) == [False, True, True, True]
    assert superuser_query(harness.database_url, "SELECT count(*) FROM app.rag_documents") == [(1,)]


def test_a_file_with_the_content_of_a_text_is_a_duplicate(harness: Harness) -> None:
    added(add_text(harness, "user_alice", "Handbook", HANDBOOK))
    file_id = upload(harness, "user_alice", "handbook.txt", HANDBOOK.encode())

    document_id = added(add_file(harness, "user_alice", file_id))

    failed = document(harness, "user_alice", document_id)
    assert (failed["status"], failed["code"]) == ("failed", "duplicate")
    assert passages(harness, document_id) == []


def test_a_long_file_with_the_content_of_a_text_is_a_duplicate(harness: Harness) -> None:
    """A text file past 100,000 characters is read in parts, at a line's end: where the file was cut is no content."""
    text = "\n".join(f"Rule {n}: refunds of kind {n} are paid within fourteen days." for n in range(2_500))
    assert 100_000 < len(text) < 200_000
    added(add_text(harness, "user_alice", "Rules", text))
    file_id = upload(harness, "user_alice", "rules.txt", text.encode())

    document_id = added(add_file(harness, "user_alice", file_id))

    assert superuser_query(harness.database_url, "SELECT count(*) FROM app.file_parts") == [(2,)]
    failed = document(harness, "user_alice", document_id)
    assert (failed["status"], failed["code"]) == ("failed", "duplicate")


def test_the_same_file_twice_is_one_document(harness: Harness) -> None:
    file_id = upload(harness, "user_alice", "handbook.txt", HANDBOOK.encode())
    first = added(add_file(harness, "user_alice", file_id))

    r = add_file(harness, "user_alice", file_id)

    assert (r.json()["already_added"], r.json()["document"]["id"]) == (True, first)


def test_only_a_file_of_ones_own_that_can_be_read_is_added(harness: Harness) -> None:
    pending = upload(harness, "user_alice", "later.txt", b"Not yet.", complete=False)
    unreadable = upload(harness, "user_alice", "photo.txt", b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
    someone_elses = upload(harness, "user_bob", "bobs.txt", b"Bob's words.")

    assert add_file(harness, "user_alice", pending).status_code == 409
    assert add_file(harness, "user_alice", unreadable).status_code == 400
    assert add_file(harness, "user_alice", someone_elses).status_code == 404
    assert add_file(harness, "user_alice", str(uuid4())).status_code == 404
    assert superuser_query(harness.database_url, "SELECT count(*) FROM app.rag_documents") == [(0,)]


def test_a_file_with_no_text_in_it_is_not_added(harness: Harness) -> None:
    blank = upload(harness, "user_alice", "blank.txt", b"   \n\n  \t \n")

    assert add_file(harness, "user_alice", blank).status_code == 400


@pytest.mark.parametrize("text", UNSEEN.values(), ids=UNSEEN)
def test_a_document_whose_text_is_nothing_anyone_sees_says_so(make_harness: Callable[..., Harness], text: str) -> None:
    embedder = Embedder()
    h = make_harness(embedding_model=embedder)
    file_id = upload(h, "user_alice", "hidden.txt", b"Something.")
    superuser_query(h.database_url, "UPDATE app.file_parts SET text = %s", (text,))

    document_id = added(add_file(h, "user_alice", file_id))

    failed = document(h, "user_alice", document_id)
    assert (failed["status"], failed["code"], failed["passage_count"]) == ("failed", "no_text", None)
    assert embedder.batches == []


def test_a_file_deleted_while_it_is_added_is_not_found(harness: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    file_id = upload(harness, "user_alice", "a.txt", b"Alpha words here.")
    files = harness.container.files.service
    get = files.get

    def get_then_delete(*args: Any) -> Any:
        file = get(*args)
        superuser_query(harness.database_url, "DELETE FROM app.files WHERE id = %s", (file_id,))
        return file

    monkeypatch.setattr(files, "get", get_then_delete)

    assert add_file(harness, "user_alice", file_id).status_code == 404
    assert superuser_query(harness.database_url, "SELECT count(*) FROM app.rag_documents") == [(0,)]


def test_deleting_the_file_deletes_its_document(harness: Harness) -> None:
    file_id = upload(harness, "user_alice", "handbook.txt", HANDBOOK.encode())
    document_id = added(add_file(harness, "user_alice", file_id))

    deleted = harness.client.delete(f"/api/v1/files/{file_id}", headers=harness.login("user_alice"))

    assert deleted.status_code == 204, deleted.text
    r = harness.client.get(f"{DOCUMENTS}/{document_id}", headers=harness.login("user_alice"))
    assert r.status_code == 404
    assert passages(harness, document_id) == []
    assert found(harness, "user_alice", "refunds") == []


def test_a_text_that_is_one_huge_paragraph_is_cut_and_searched(harness: Harness) -> None:
    text = " ".join(f"word{n}" for n in range(12_000))  # no line, no sentence
    document_id = added(add_text(harness, "user_alice", "One paragraph", text))

    ready = document(harness, "user_alice", document_id)

    assert ready["status"] == "ready"
    assert ready["passage_count"] > 30
    assert all(len(stored) <= 2_000 for _, stored, _ in passages(harness, document_id))
    assert any("word11999" in found_text for found_text in found(harness, "user_alice", "word11999"))


@pytest.mark.parametrize(
    "sentence",
    ["机器学习是人工智能的一个分支。", "การเรียนรู้ของเครื่องเป็นสาขาหนึ่งของปัญญาประดิษฐ์"],
    ids=["chinese", "thai"],
)
def test_a_text_without_spaces_between_words_is_cut_and_found(harness: Harness, sentence: str) -> None:
    # A few thousand characters and not one space: cut at the sentence ends or between characters.
    text = (sentence * 600)[:5_000]
    document_id = added(add_text(harness, "user_alice", "Unspaced", text))

    ready = document(harness, "user_alice", document_id)

    assert ready["status"] == "ready"
    assert ready["passage_count"] >= 3
    assert all(len(stored) <= 2_000 for _, stored, _ in passages(harness, document_id))
    assert found(harness, "user_alice", sentence)


# -- Whose it is ----------------------------------------------------------------------------------------------------


ACME = "org_acme"
OTHER = "org_other"
ORG_DOCUMENTS = f"/api/v1/orgs/{ACME}/rag/documents"


@pytest.fixture(name="people")
def people_fixture(harness: Harness) -> dict[str, dict[str, str]]:
    """Alice administers Acme, Bob and Dana are members of it, Carol administers another organization."""
    harness.directory.set("user_alice", [ExternalMembership(ACME, Role.ADMIN)])
    harness.directory.set("user_bob", [ExternalMembership(ACME, Role.MEMBER)])
    harness.directory.set("user_dana", [ExternalMembership(ACME, Role.MEMBER)])
    harness.directory.set("user_carol", [ExternalMembership(OTHER, Role.ADMIN)])
    people = {name: harness.login(f"user_{name}") for name in ("alice", "bob", "dana", "carol")}
    for name in ("alice", "bob", "dana"):
        assert harness.client.get(ORG_DOCUMENTS, headers=people[name]).status_code == 200
    return people


def test_one_users_documents_reach_no_one_else(harness: Harness) -> None:
    document_id = added(add_text(harness, "user_alice", "Mine", "The vault code is 4481."))
    bob = harness.login("user_bob")

    assert harness.client.get(DOCUMENTS, headers=bob).json()["items"] == []
    assert harness.client.get(f"{DOCUMENTS}/{document_id}", headers=bob).status_code == 404
    assert harness.client.delete(f"{DOCUMENTS}/{document_id}", headers=bob).status_code == 404
    assert harness.client.post(f"{DOCUMENTS}/{document_id}/retry", headers=bob).status_code == 404
    assert found(harness, "user_bob", "vault code 4481") == []
    r = ask(harness, "user_bob", "What is the vault code?")
    assert (r.json()["found"], r.json()["citations"]) == (False, [])
    assert "4481" not in r.text


def test_an_organizations_documents_and_ones_own_are_apart(harness: Harness, people: dict[str, dict[str, str]]) -> None:
    own = added(add_text(harness, "user_alice", "Own", "My private budget is 90."))
    org = added(add_text(harness, "user_bob", "Ours", "The team budget is 500.", org=ACME))

    assert found(harness, "user_alice", "budget") == ["My private budget is 90."]
    assert found(harness, "user_bob", "budget", org=ACME) == ["The team budget is 500."]
    assert found(harness, "user_alice", "budget", org=ACME) == ["The team budget is 500."]
    for name, headers in people.items():
        expected = 200 if name in ("alice", "bob", "dana") else 404
        assert harness.client.get(f"{ORG_DOCUMENTS}/{org}", headers=headers).status_code == expected, name
        assert harness.client.get(f"{ORG_DOCUMENTS}/{own}", headers=headers).status_code == 404, name
    carol = people["carol"]
    assert harness.client.get(ORG_DOCUMENTS, headers=carol).status_code == 404
    assert search(harness, "user_carol", "budget", org=ACME).status_code == 404
    assert ask(harness, "user_carol", "budget?", org=ACME).status_code == 404
    assert found(harness, "user_carol", "budget", org=OTHER) == []


def test_a_member_deletes_what_they_added_and_an_admin_anything(
    harness: Harness, people: dict[str, dict[str, str]]
) -> None:
    bobs = added(add_text(harness, "user_bob", "Bob's", "One.", org=ACME))
    danas = added(add_text(harness, "user_dana", "Dana's", "Two.", org=ACME))

    listed = harness.client.get(ORG_DOCUMENTS, headers=people["bob"]).json()
    assert listed["can"] == {"add": True, "delete": False}
    assert {d["title"]: d["can_delete"] for d in listed["items"]} == {"Bob's": True, "Dana's": False}
    assert harness.client.delete(f"{ORG_DOCUMENTS}/{danas}", headers=people["bob"]).status_code == 403
    assert harness.client.delete(f"{ORG_DOCUMENTS}/{bobs}", headers=people["bob"]).status_code == 204
    assert harness.client.delete(f"{ORG_DOCUMENTS}/{danas}", headers=people["alice"]).status_code == 204
    assert harness.client.delete(f"{ORG_DOCUMENTS}/{danas}", headers=people["alice"]).status_code == 404
    audited = superuser_query(
        harness.database_url,
        "SELECT action, target_type, target_id, outcome FROM app.audit_log ORDER BY id",
    )
    assert audited == [
        ("knowledge:delete", "document", danas, "denied"),
        ("knowledge:delete", "document", bobs, "succeeded"),
        ("knowledge:delete", "document", danas, "succeeded"),
    ]
    assert passages(harness, bobs) == passages(harness, danas) == []


def test_a_member_removed_from_the_organization_adds_and_reads_nothing(
    harness: Harness, people: dict[str, dict[str, str]]
) -> None:
    added(add_text(harness, "user_bob", "Ours", "The team budget is 500.", org=ACME))
    harness.directory.set("user_bob", [])
    harness.clock.advance(hours=25)  # the cached membership is read again
    bob = harness.login("user_bob")

    assert search(harness, "user_bob", "budget", org=ACME).status_code == 404
    assert harness.client.post(ORG_DOCUMENTS, json={"title": "t", "text": "x"}, headers=bob).status_code == 404


# -- Requests sent again, limits, and no model ----------------------------------------------------------------------


def test_a_create_sent_again_with_its_key_adds_nothing(harness: Harness) -> None:
    key = {"Idempotency-Key": "key-1"}
    first = add_text(harness, "user_alice", "Handbook", HANDBOOK, headers=key)
    again = add_text(harness, "user_alice", "Handbook", HANDBOOK, headers=key)

    assert (again.status_code, again.json()) == (201, first.json())
    assert again.headers["Idempotent-Replayed"] == "true"
    assert add_text(harness, "user_alice", "Other", "Other words.", headers=key).status_code == 422


def test_a_knowledge_base_holds_so_many_documents(make_harness: Callable[..., Harness]) -> None:
    h = make_harness(settings_overrides={"rag_max_documents_per_owner": 1})
    first = added(add_text(h, "user_alice", "First", "One."))

    assert add_text(h, "user_alice", "Second", "Two.").status_code == 409
    assert add_text(h, "user_alice", "First again", "One.").json()["document"]["id"] == first  # holds it already
    assert add_text(h, "user_bob", "Bob's", "Two.").status_code == 201  # another knowledge base


def test_a_user_searches_and_asks_so_often_a_minute(make_harness: Callable[..., Harness]) -> None:
    embedder = Embedder()
    h = make_harness(settings_overrides={"rag_searches_per_user_per_minute": 2}, embedding_model=embedder)
    added(add_text(h, "user_alice", "Handbook", HANDBOOK))

    assert search(h, "user_alice", "refunds").status_code == 200
    assert ask(h, "user_alice", "refunds?").status_code == 200  # an answer searches first
    r = search(h, "user_alice", "refunds")
    assert (r.status_code, int(r.headers["Retry-After"]) >= 1) == (429, True)
    assert search(h, "user_bob", "refunds").status_code == 200  # another user
    assert len([purpose for purpose, _ in embedder.batches if purpose == "query"]) == 3  # none for the refused one


def test_without_an_embedding_model_it_says_what_to_set(make_harness: Callable[..., Harness]) -> None:
    h = make_harness(settings_overrides={"llm_mode": "disabled"})
    alice = h.login("user_alice")

    listed = h.client.get(DOCUMENTS, headers=alice)
    assert listed.status_code == 200
    assert (listed.json()["available"], listed.json()["answers"]) == (False, False)
    for r in (
        add_text(h, "user_alice", "Handbook", HANDBOOK),
        search(h, "user_alice", "refunds"),
        ask(h, "user_alice", "refunds?"),
        h.client.post(f"{DOCUMENTS}/{uuid4()}/retry", headers=alice),
    ):
        assert r.status_code == 503, r.text
    assert "LLM_MODE" in add_text(h, "user_alice", "Handbook", HANDBOOK).json()["detail"]


def test_without_a_chat_model_the_list_says_that_nothing_is_answered(make_harness: Callable[..., Harness]) -> None:
    h = make_harness(chat_model=None)  # embeddings only: passages are found, no answer is written

    listed = h.client.get(DOCUMENTS, headers=h.login("user_alice")).json()
    assert (listed["available"], listed["answers"]) == (True, False)
    added(add_text(h, "user_alice", "Handbook", HANDBOOK))
    assert search(h, "user_alice", "refunds").status_code == 200
    assert ask(h, "user_alice", "refunds?").status_code == 503


# -- An organization's routes refuse what the personal ones refuse ----------------------------------------------------


def test_an_organizations_routes_refuse_what_the_personal_ones_refuse(make_harness: Callable[..., Harness]) -> None:
    h = make_harness(settings_overrides={"rag_max_documents_per_owner": 1})
    h.directory.set("user_alice", [ExternalMembership(ACME, Role.ADMIN)])

    assert add_text(h, "user_alice", "Blank", "\u200b", org=ACME).status_code == 400
    assert search(h, "user_alice", "\u200b", org=ACME).status_code == 400
    assert ask(h, "user_alice", "\u200b", org=ACME).status_code == 400
    # pack:scrape:start
    assert add_page(h, "user_alice", "http://127.0.0.1/", org=ACME).status_code == 400  # while there is room
    # pack:scrape:end
    one = added(add_text(h, "user_alice", "First", "One.", org=ACME))
    assert add_text(h, "user_alice", "Second", "Two.", org=ACME).status_code == 409
    retry = h.client.post(f"{ORG_DOCUMENTS}/{one}/retry", headers=h.login("user_alice"))
    assert retry.status_code == 409
    # pack:scrape:start
    assert add_page(h, "user_alice", ARTICLE, org=ACME).status_code == 409
    # pack:scrape:end


def test_an_organizations_searches_and_pages_are_limited(make_harness: Callable[..., Harness]) -> None:
    limits = {"rag_searches_per_user_per_minute": 1}
    limits["scrape_pages_per_user_per_minute"] = 1  # pack:scrape
    h = make_harness(settings_overrides=limits)
    h.directory.set("user_alice", [ExternalMembership(ACME, Role.ADMIN)])

    assert search(h, "user_alice", "anything", org=ACME).status_code == 200
    assert search(h, "user_alice", "anything", org=ACME).status_code == 429
    assert ask(h, "user_alice", "anything", org=ACME).status_code == 429
    # pack:scrape:start
    assert add_page(h, "user_alice", ARTICLE, org=ACME).status_code == 201
    assert add_page(h, "user_alice", "https://example.org/other", org=ACME).status_code == 429
    # pack:scrape:end


# pack:scrape:start
# -- A page, by its address -----------------------------------------------------------------------------------------

PAGES = "/api/v1/rag/pages"
ARTICLE = "https://example.com/article"  # the mock reader's sample article


def add_page(harness: Harness, user: str, url: str, *, org: str | None = None) -> Response:
    path = PAGES if org is None else f"/api/v1/orgs/{org}/rag/pages"
    return harness.client.post(path, json={"url": url}, headers=harness.login(user))


def test_a_page_is_read_added_and_found(harness: Harness) -> None:
    r = add_page(harness, "user_alice", ARTICLE)
    assert r.status_code == 201, r.text
    created = r.json()["document"]
    assert (created["source"], created["url"], created["title"]) == ("url", ARTICLE, "How to read a page")

    assert document(harness, "user_alice", created["id"])["status"] == "ready"
    assert any("Headings and paragraphs" in text for text in found(harness, "user_alice", "headings and paragraphs"))
    again = add_page(harness, "user_alice", ARTICLE)
    assert (again.json()["already_added"], again.json()["document"]["id"]) == (True, created["id"])


def test_two_addresses_the_mock_has_no_copy_of_are_two_documents(harness: Harness) -> None:
    """A document is found again by its text (RAG-02): the mock gives each address a page of its own."""
    urls = ["https://example.org/pricing", "https://example.org/about", "https://example.org/pricing"]

    answers = [add_page(harness, "user_alice", url).json() for url in urls]

    assert [answer["already_added"] for answer in answers] == [False, False, True]
    assert answers[0]["document"]["id"] != answers[1]["document"]["id"]


# pack:websearch:start
def test_what_the_web_search_finds_can_be_added_and_told_apart(harness: Harness) -> None:
    """The mocks of web search, page reading and the models work together on a first run."""
    r = harness.client.post("/api/v1/websearch", json={"query": "passkeys"}, headers=harness.login("user_alice"))
    assert r.status_code == 200, r.text

    answers = [add_page(harness, "user_alice", result["url"]) for result in r.json()["results"]]

    assert [(a.status_code, a.json().get("already_added")) for a in answers] == [(201, False)] * 3, answers[0].text
    documents = [a.json()["document"] for a in answers]
    assert [d["title"] for d in documents] == ["An overview", "Questions and answers", "A closer look"]
    r = search(harness, "user_alice", "questions and answers")
    assert r.json()["passages"][0]["document_id"] == documents[1]["id"]


# pack:websearch:end


def test_a_page_longer_than_is_read_is_added_in_its_first_part_and_says_so(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    paragraphs = "".join(f"<p>Rule {n} about refunds.</p>" for n in range(6_000))  # more than one read keeps
    monkeypatch.setitem(mock_reader._PAGES, "/long", f"<title>Every rule</title><body>{paragraphs}</body>")

    r = add_page(harness, "user_alice", "https://example.com/long")

    assert (r.status_code, r.json()["truncated"]) == (201, True), r.text
    assert add_page(harness, "user_alice", ARTICLE).json()["truncated"] is False


def test_an_address_too_long_to_keep_after_a_redirect_leaves_the_one_asked_for(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cut to what the column holds, it would be the address of another page, or of none."""
    read = mock_reader.MockReader.read

    def redirected(reader: mock_reader.MockReader, url: str) -> object:
        return replace(read(reader, url), final_url=f"{url}?session={'x' * 2_000}")

    monkeypatch.setattr(mock_reader.MockReader, "read", redirected)

    r = add_page(harness, "user_alice", ARTICLE)

    assert (r.status_code, r.json()["document"]["url"]) == (201, ARTICLE), r.text


@pytest.mark.parametrize("needs_javascript", [False, True])
def test_a_page_cut_before_any_of_its_text_is_not_said_to_hold_none(
    harness: Harness, monkeypatch: pytest.MonkeyPatch, needs_javascript: bool
) -> None:
    """A large script or picture ahead of the text, or a read that ran out of time: what the page holds is not known,
    nor whether it needs its scripts to show it."""
    read = mock_reader.MockReader.read

    def cut(reader: mock_reader.MockReader, url: str) -> object:
        return replace(read(reader, url), markdown="", truncated=True, needs_javascript=needs_javascript)

    monkeypatch.setattr(mock_reader.MockReader, "read", cut)

    r = add_page(harness, "user_alice", ARTICLE)

    assert (r.status_code, r.json()["code"], r.json()["detail"]) == (
        400,
        "INVALID_REQUEST",
        "None of this page's text could be read, so it cannot be added. It is too large, or reading it took too long.",
    )
    assert superuser_query(harness.database_url, "SELECT count(*) FROM app.rag_documents") == [(0,)]


@pytest.mark.parametrize("truncated", [False, True], ids=["whole", "cut"])
@pytest.mark.parametrize("markdown", UNSEEN.values(), ids=UNSEEN)
def test_a_page_of_which_nothing_is_seen_adds_nothing(
    harness: Harness, monkeypatch: pytest.MonkeyPatch, markdown: str, truncated: bool
) -> None:
    read = mock_reader.MockReader.read

    def unseen(reader: mock_reader.MockReader, url: str) -> object:
        return replace(read(reader, url), markdown=markdown, truncated=truncated)

    monkeypatch.setattr(mock_reader.MockReader, "read", unseen)

    r = add_page(harness, "user_alice", ARTICLE)

    assert (r.status_code, r.json().get("code")) == (400, "INVALID_REQUEST"), r.text
    assert r.json()["detail"].startswith("None of this page's text" if truncated else "This page holds no text")
    assert superuser_query(harness.database_url, "SELECT count(*) FROM app.rag_documents") == [(0,)]


@pytest.mark.parametrize(
    "url",
    ["https://example.com/empty", "https://example.com/javascript", "https://example.com/gone", "http://127.0.0.1/"],
    ids=["empty", "needs-javascript", "no-page", "not-public"],
)
def test_a_page_that_cannot_be_added_adds_nothing(harness: Harness, url: str) -> None:
    r = add_page(harness, "user_alice", url)

    assert r.status_code == 400, r.text
    assert superuser_query(harness.database_url, "SELECT count(*) FROM app.rag_documents") == [(0,)]


def test_a_page_counts_against_the_limits_of_reading(make_harness: Callable[..., Harness]) -> None:
    h = make_harness(settings_overrides={"scrape_pages_per_user_per_minute": 1})
    assert add_page(h, "user_alice", ARTICLE).status_code == 201

    assert add_page(h, "user_alice", "https://example.org/other").status_code == 429
    assert add_page(h, "user_bob", "https://example.org/other").status_code == 201
    assert add_page(h, "user_alice", "https://example.org/second").status_code == 429


def test_a_page_counts_against_the_persons_day_of_reading(make_harness: Callable[..., Harness]) -> None:
    h = make_harness(settings_overrides={"scrape_pages_per_user_per_day": 1})
    assert add_page(h, "user_alice", ARTICLE).status_code == 201

    refused = add_page(h, "user_alice", "https://example.org/other")

    assert (refused.status_code, refused.json()["code"]) == (429, "BUDGET_EXCEEDED")
    assert add_page(h, "user_bob", "https://example.org/other").status_code == 201


def test_a_full_knowledge_base_reads_no_page(
    make_harness: Callable[..., Harness], monkeypatch: pytest.MonkeyPatch
) -> None:
    h = make_harness(settings_overrides={"rag_max_documents_per_owner": 1})
    added(add_text(h, "user_alice", "First", "One."))
    read: list[str] = []  # reading a page is paid for
    monkeypatch.setattr(ScrapeService, "read", lambda _self, _ctx, url: read.append(url))

    assert add_page(h, "user_alice", ARTICLE).status_code == 409
    assert read == []


def test_with_reading_off_a_page_is_refused(make_harness: Callable[..., Harness]) -> None:
    h = make_harness(settings_overrides={"scrape_mode": "disabled"})

    assert add_page(h, "user_alice", ARTICLE).status_code == 503


def test_an_organization_adds_pages_of_its_own(harness: Harness, people: dict[str, dict[str, str]]) -> None:
    created = add_page(harness, "user_bob", ARTICLE, org=ACME)
    assert created.status_code == 201, created.text

    assert harness.client.get(DOCUMENTS, headers=people["bob"]).json()["items"] == []
    assert add_page(harness, "user_carol", ARTICLE, org=ACME).status_code == 404


# pack:scrape:end
