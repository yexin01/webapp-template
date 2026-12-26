"""The text operations over HTTP (TXT-01 to TXT-06): who may call them, the bounds of a request, the order of the
limits, and what each failure answers. The model is the mock or a script: no provider is called here."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import anyio
import httpx
import pytest

from app.kernel.errors import DependencyUnavailableError
from app.kernel.infrastructure.db import API_ROLE
from app.kernel.tenancy import Role
from app.modules.identity.domain import ExternalMembership
from app.modules.llm.api import ChatRequest, ChatResult, StopReason
from app.modules.nlp.domain import (
    LANGUAGES,
    OUT_OF_TIME,
    REFUSED,
    SUMMARY_NOW,
    TRANSLATION_NOW,
    UNFINISHED,
    UNUSABLE,
)
from tests.conftest import Harness
from tests.llm_fakes import ScriptedChatModel, Step, says
from tests.openapi_contract import Contract
from tests.waiter_places import waiting_for_a_connection

pytestmark = pytest.mark.db

API = "/api/v1"
CONTRACT = Contract()
ACME = "org_acme"
GUIDE = Path(__file__).parents[4] / "docs/features/nlp.md"
MOCK = "This is the mock model: LLM_MODE is mock, so no provider was called. You wrote: "
TEXT = "The office opens at nine and closes at five on every working day of the year. " * 6
LABELS = [{"name": "hours", "description": "When a place is open"}, {"name": "other"}]
FIELDS = [{"name": "opens"}, {"name": "days", "many": True}]
# What each operation needs besides the text.
MORE: dict[str, dict[str, Any]] = {
    "summarize": {},
    "classify": {"labels": LABELS},
    "extract": {"fields": FIELDS},
    "translate": {"target": "de"},
    "redact": {},
}
MODEL_OPERATIONS = ("summarize", "classify", "extract", "translate")
GOOD = {
    "summarize": "Open from nine to five on working days.",
    "classify": '{"label": "hours"}',
    "extract": '{"opens": "nine", "days": ["working days"]}',
    "translate": "Das Büro öffnet um neun.",
}
CONTEXTS = ("personal", "organization")
NO_COUNTS = {"iban": 0, "email": 0, "ip": 0, "card": 0, "phone": 0}

every_operation = pytest.mark.parametrize("operation", list(MORE))
every_model_operation = pytest.mark.parametrize("operation", MODEL_OPERATIONS)
both_contexts = pytest.mark.parametrize("context", CONTEXTS)


def member(h: Harness, user: str = "user_alice") -> dict[str, str]:
    """The headers of a signed-in user who is a member of the organization."""
    h.directory.set(user, [ExternalMembership(ACME, Role.MEMBER)])
    return h.login(user)


def path(operation: str, context: str = "personal") -> str:
    return f"{API}/nlp/{operation}" if context == "personal" else f"{API}/orgs/{ACME}/nlp/{operation}"


def run(h: Harness, headers: dict[str, str], operation: str, context: str = "personal", **body: Any) -> httpx.Response:
    return h.client.post(path(operation, context), json={"text": TEXT, **MORE[operation], **body}, headers=headers)


def problem(response: httpx.Response) -> tuple[int, str]:
    assert response.headers["content-type"].startswith("application/problem+json")
    return response.status_code, response.json()["code"]


# -- What each operation answers -------------------------------------------------------------------------------------


@both_contexts
def test_each_operation_answers_on_the_mock_model_and_says_that_the_mock_wrote_it(
    harness: Harness, context: str
) -> None:
    """TXT-01, LLM-08: a clone works without a key, for a person and for a member of an organization."""
    alice = member(harness)
    answers = {operation: run(harness, alice, operation, context) for operation in MORE}
    assert {operation: answer.status_code for operation, answer in answers.items()} == dict.fromkeys(MORE, 200)
    bodies = {operation: answer.json() for operation, answer in answers.items()}
    for operation in MODEL_OPERATIONS:
        spent = bodies[operation].pop("run")
        assert (spent["provider"], spent["model"], spent["calls"]) == ("mock", "mock-model", 1)
        assert spent["input_tokens"] > 0
        assert spent["output_tokens"] > 0
    assert bodies == {
        "summarize": {"summary": MOCK + SUMMARY_NOW, "unchanged": False, "parts": 1, "removed": None},
        "classify": {"labels": ["hours"], "removed": None},
        "extract": {"values": {"opens": None, "days": []}, "removed": None},
        "translate": {
            "translation": MOCK + TRANSLATION_NOW,
            "target": "de",
            "source": None,
            "unchanged": False,
            "parts": 1,
            "removed": None,
        },
        "redact": {"text": TEXT.strip(), "counts": NO_COUNTS},
    }


def test_the_request_the_guide_shows_gets_the_answer_the_guide_shows(harness: Harness) -> None:
    """TXT-01: readers copy the request of docs/features/nlp.md, so it is sent as it is written there, to the mock
    model a clone starts with, and what comes back is what the guide prints under it."""
    guide = GUIDE.read_text(encoding="utf-8")
    [request] = re.findall(r"^```http\n(.*?)^```$", guide, re.MULTILINE | re.DOTALL)
    [answer] = re.findall(r"^```json answer\n(.*?)^```$", guide, re.MULTILINE | re.DOTALL)
    head, body = request.strip().split("\n\n", 1)
    method, target = head.splitlines()[0].split(" ")
    headers = {**member(harness), "content-type": "application/json"}

    sent = harness.client.request(method, target, content=body.encode(), headers=headers)

    assert sent.status_code == 200
    assert sent.json() == json.loads(answer)


def test_the_answers_of_a_model_are_returned_checked_and_typed(make_harness: Callable[..., Harness]) -> None:
    """TXT-01, TXT-04: the labels as they were offered, every field of its type, and what it cost."""
    model = ScriptedChatModel(
        says(" Open nine to five.\n"),
        says('{"labels": ["OTHER", "hours"]}'),
        says('{"opens": "nine", "seats": 12, "price": 9.5, "open_now": true, "since": "2019-03-01", "days": []}'),
        says("Geöffnet von neun bis fünf."),
    )
    h = make_harness(chat_model=model)
    alice = member(h)
    fields = [
        {"name": "opens", "required": True},
        {"name": "seats", "type": "integer"},
        {"name": "price", "type": "number"},
        {"name": "open_now", "type": "boolean"},
        {"name": "since", "type": "date"},
        {"name": "days", "many": True},
    ]
    scripted = {"provider": "scripted", "model": "scripted-model", "calls": 1, "input_tokens": 10, "output_tokens": 5}
    assert run(h, alice, "summarize", length="short", format="bullets", language="DE").json() == {
        "summary": "Open nine to five.",
        "unchanged": False,
        "parts": 1,
        "run": scripted,
        "removed": None,
    }
    assert run(h, alice, "classify", multiple=True).json() == {
        "labels": ["hours", "other"],
        "run": scripted,
        "removed": None,
    }
    assert run(h, alice, "extract", fields=fields).json()["values"] == {
        "opens": "nine",
        "seats": 12,
        "price": 9.5,
        "open_now": True,
        "since": "2019-03-01",
        "days": [],
    }
    assert run(h, alice, "translate", target="de", source="EN").json() == {
        "translation": "Geöffnet von neun bis fünf.",
        "target": "de",
        "source": "en",
        "unchanged": False,
        "parts": 1,
        "run": scripted,
        "removed": None,
    }
    summary, *_ = model.requests
    assert "in German" in (summary.system or "")
    assert "60 words" in (summary.system or "")


def test_a_text_that_needs_no_model_is_answered_without_one(make_harness: Callable[..., Harness]) -> None:
    """TXT-01, TXT-04: a text shorter than its summary would be, and one in the language asked for, come back as
    they are and say so; no model is named, because none was asked."""
    model = ScriptedChatModel()
    h = make_harness(chat_model=model)
    alice = member(h)
    nobody = {"provider": None, "model": None, "calls": 0, "input_tokens": 0, "output_tokens": 0}
    assert run(h, alice, "summarize", text="Closed on Sundays.").json() == {
        "summary": "Closed on Sundays.",
        "unchanged": True,
        "parts": 1,
        "run": nobody,
        "removed": None,
    }
    assert run(h, alice, "translate", text="Sonntags geschlossen.", target="de", source="de").json() == {
        "translation": "Sonntags geschlossen.",
        "target": "de",
        "source": "de",
        "unchanged": True,
        "parts": 1,
        "run": nobody,
        "removed": None,
    }
    assert model.requests == []


def test_the_languages_are_listed_for_whoever_is_signed_in(harness: Harness) -> None:
    """TXT-01: the table a target or a summary's language is chosen from."""
    listed = harness.client.get(f"{API}/nlp/languages", headers=harness.login("user_alice"))
    assert listed.status_code == 200
    assert listed.json() == {"languages": [{"tag": language.tag, "name": language.name} for language in LANGUAGES]}
    assert problem(harness.client.get(f"{API}/nlp/languages")) == (401, "UNAUTHENTICATED")


def test_a_burst_for_the_languages_waits_its_turn_and_none_is_refused(
    make_harness: Callable[..., Harness], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The route only asks who the caller is, a read of the database. More requests at once than there are places to
    wait for a connection must queue on the event loop, not be refused (ARCH-08)."""
    h = make_harness({"database_connect_timeout_seconds": 30})  # only ends a broken test
    alice = h.login("user_alice")
    assert h.client.get(f"{API}/nlp/languages", headers=alice).status_code == 200  # the user is known from here
    database = h.container.kernel.database
    burst = 3 * database.role_waiters_limits[API_ROLE]

    gates: list[anyio.Semaphore] = []
    semaphore = anyio.Semaphore

    def recorded(initial_value: int) -> anyio.Semaphore:
        gates.append(semaphore(initial_value))
        return gates[-1]

    monkeypatch.setattr(anyio, "Semaphore", recorded)
    pool = database._pool(API_ROLE)
    held = [pool.getconn() for _ in range(pool.max_size)]
    answered: list[int] = []

    async def together() -> None:
        transport = httpx.ASGITransport(app=h.client.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:

            async def ask() -> None:
                answered.append((await client.get(f"{API}/nlp/languages", headers=alice)).status_code)

            with anyio.fail_after(60):  # only ends a broken test
                async with anyio.create_task_group() as group:
                    for _ in range(burst):
                        group.start_soon(ask)
                    # Each request is answered, waits for a connection, or waits for its turn.
                    queued = lambda: sum(gate.statistics().tasks_waiting for gate in gates)  # noqa: E731
                    while len(answered) + waiting_for_a_connection(database, API_ROLE) + queued() < burst:
                        await anyio.sleep(0.01)
                    while held:
                        pool.putconn(held.pop())

    try:
        anyio.run(together)
    finally:
        while held:
            pool.putconn(held.pop())
    assert answered == [200] * burst


def test_the_largest_texts_are_read_in_parts_on_the_mock(harness: Harness) -> None:
    """TXT-02: 200,000 characters to summarize are 17 parts and one more call, 50,000 to translate are 9, and the
    padding around a text is not counted."""
    alice = member(harness)
    summary = run(harness, alice, "summarize", text=" " * 40 + "x" * 200_000 + "\u200b" * 40).json()
    assert (summary["parts"], summary["run"]["calls"], summary["unchanged"]) == (17, 18, False)
    translation = run(harness, alice, "translate", text="y" * 50_000).json()
    assert (translation["parts"], translation["run"]["calls"]) == (9, 9)
    assert run(harness, alice, "classify", text="z" * 20_000).status_code == 200
    assert run(harness, alice, "redact", text="9" * 200_000).status_code == 200


def test_the_most_fields_with_the_most_choices_are_read(make_harness: Callable[..., Harness]) -> None:
    """TXT-02: the bounds themselves are inside: 30 fields, each a choice of 50 values."""
    names = [f"field_{number}" for number in range(30)]
    values = [f"choice {number}" for number in range(50)]
    model = ScriptedChatModel(says(json.dumps(dict.fromkeys(names))))
    h = make_harness(chat_model=model)
    fields = [{"name": name, "type": "choice", "values": values} for name in names]
    answered = run(h, member(h), "extract", fields=fields)
    assert answered.status_code == 200, answered.text
    assert answered.json()["values"] == dict.fromkeys(names)


# -- Who may call ----------------------------------------------------------------------------------------------------


@every_operation
def test_an_operation_needs_a_session(harness: Harness, operation: str) -> None:
    """TXT-01."""
    assert problem(run(harness, {}, operation)) == (401, "UNAUTHENTICATED")


@every_operation
def test_a_stranger_to_the_organization_is_answered_like_a_missing_route(harness: Harness, operation: str) -> None:
    """TXT-01, TEN-05."""
    harness.directory.set("user_bob", [])
    assert problem(run(harness, harness.login("user_bob"), operation, "organization")) == (404, "NOT_FOUND")


# -- The bounds of a request (TXT-02) --------------------------------------------------------------------------------

OUT_OF_BOUNDS: list[tuple[str, dict[str, Any]]] = [
    ("summarize", {}),
    ("summarize", {"text": ""}),
    ("summarize", {"text": " \u200b\n"}),
    ("summarize", {"text": "\u00a0\ufe0f"}),  # a space and a selector after it, which selects nothing there
    ("summarize", {"text": "x" * 200_001}),
    ("summarize", {"text": 7}),
    ("summarize", {"text": TEXT, "length": "huge"}),
    ("summarize", {"text": TEXT, "format": "table"}),
    ("summarize", {"text": TEXT, "language": "tlh"}),
    ("summarize", {"text": TEXT, "language": ""}),
    ("summarize", {"text": TEXT, "redact": "perhaps"}),
    ("summarize", {"text": TEXT, "unknown": 1}),
    ("classify", {"text": TEXT}),
    ("classify", {"text": TEXT, "labels": []}),
    ("classify", {"text": TEXT, "labels": [{"name": "only"}]}),
    ("classify", {"text": TEXT, "labels": [{"name": f"label {n}"} for n in range(51)]}),
    ("classify", {"text": TEXT, "labels": [{"name": "same"}, {"name": "SAME"}]}),
    ("classify", {"text": TEXT, "labels": [{"name": "  "}, {"name": "b"}]}),
    ("classify", {"text": TEXT, "labels": [{"name": "\u00a0\ufe0f"}, {"name": "b"}]}),
    ("classify", {"text": TEXT, "labels": [{"name": "x" * 61}, {"name": "b"}]}),
    ("classify", {"text": TEXT, "labels": [{"name": "a", "description": "d" * 201}, {"name": "b"}]}),
    ("classify", {"text": TEXT, "labels": [{"name": "a", "weight": 2}, {"name": "b"}]}),
    ("classify", {"text": TEXT, "labels": ["hours", "other"]}),
    ("classify", {"text": TEXT, "labels": "hours, other"}),
    ("classify", {"text": TEXT, "labels": LABELS, "multiple": "some"}),
    ("classify", {"text": "x" * 20_001, "labels": LABELS}),
    ("extract", {"text": TEXT}),
    ("extract", {"text": TEXT, "fields": []}),
    ("extract", {"text": TEXT, "fields": [{"name": f"field_{n}"} for n in range(31)]}),
    ("extract", {"text": TEXT, "fields": [{"name": "Total"}]}),
    ("extract", {"text": TEXT, "fields": [{"name": "a" * 41}]}),
    ("extract", {"text": TEXT, "fields": [{"name": "total"}, {"name": "total"}]}),
    ("extract", {"text": TEXT, "fields": [{"name": "total", "type": "money"}]}),
    ("extract", {"text": TEXT, "fields": [{"name": "state", "type": "choice"}]}),
    ("extract", {"text": TEXT, "fields": [{"name": "state", "type": "choice", "values": ["open"]}]}),
    ("extract", {"text": TEXT, "fields": [{"name": "state", "type": "choice", "values": [str(n) for n in range(51)]}]}),
    ("extract", {"text": TEXT, "fields": [{"name": "state", "values": ["open", "closed"]}]}),
    ("extract", {"text": TEXT, "fields": [{"name": "paid", "type": "boolean", "many": True}]}),
    ("extract", {"text": "x" * 20_001, "fields": FIELDS}),
    ("translate", {"text": TEXT}),
    ("translate", {"text": TEXT, "target": "tlh"}),
    ("translate", {"text": TEXT, "target": ""}),
    ("translate", {"text": TEXT, "target": "German"}),
    ("translate", {"text": TEXT, "target": "de", "source": "xx"}),
    ("translate", {"text": "x" * 50_001, "target": "de"}),
    ("redact", {}),
    ("redact", {"text": "\n"}),
    ("redact", {"text": "\u3000\U000e0100\n"}),
    ("redact", {"text": "x" * 200_001}),
    ("redact", {"text": TEXT, "kinds": []}),
    ("redact", {"text": TEXT, "kinds": ["email", "email"]}),
    ("redact", {"text": TEXT, "kinds": ["name"]}),
    ("redact", {"text": TEXT, "kinds": ["iban", "email", "ip", "card", "phone", "email"]}),
    ("redact", {"text": TEXT, "kinds": "email"}),
    ("redact", {"text": TEXT, "redact": True}),
]


@pytest.mark.parametrize(("operation", "body"), OUT_OF_BOUNDS, ids=[f"{o} {str(b)[:60]}" for o, b in OUT_OF_BOUNDS])
def test_a_request_outside_the_bounds_is_refused_before_anything_counts(
    make_harness: Callable[..., Harness], operation: str, body: dict[str, Any]
) -> None:
    """TXT-02: a 422 asks no model and uses nothing of the caller's minute."""
    model = ScriptedChatModel()
    h = make_harness({"nlp_calls_per_user_per_minute": 1}, chat_model=model)
    alice = member(h)
    refused = h.client.post(path(operation), json=body, headers=alice)
    assert problem(refused) == (422, "VALIDATION_FAILED")
    assert model.requests == []
    assert run(h, alice, "redact").status_code == 200  # the one operation of this minute was not used up


def test_a_refused_request_repeats_nothing_of_what_was_sent(harness: Harness) -> None:
    """TXT-06: the problem names the field, never its value."""
    alice = member(harness)
    refusals = [
        run(harness, alice, "summarize", text="my-private-diagnosis " * 10_000),
        run(harness, alice, "classify", labels=[{"name": "Diagnosis-A"}, {"name": "diagnosis-a"}]),
        run(harness, alice, "extract", fields=[{"name": "Diagnosis-Code"}]),
        run(harness, alice, "extract", fields=[{"name": "code", "type": "choice", "values": ["diagnosis-b"]}]),
        run(harness, alice, "translate", target="diagnosis"),
        run(harness, alice, "redact", kinds=["diagnosis"]),
    ]
    for refused in refusals:
        assert refused.status_code == 422
        assert "diagnosis" not in refused.text.lower()


@every_operation
@both_contexts
def test_a_body_that_cannot_be_read_is_the_400_the_contract_declares(
    make_harness: Callable[..., Harness], operation: str, context: str
) -> None:
    """API-07: the framework refuses a body it cannot read (JSON that is not UTF-8) before a rule of the pack sees
    it, on every operation, redaction included. The contract declares that answer for each of them, no model is
    asked and nothing of the caller's minute is used."""
    model = ScriptedChatModel()
    h = make_harness({"nlp_calls_per_user_per_minute": 1}, chat_model=model)
    alice = member(h)
    unreadable = {**alice, "content-type": "application/json"}

    unread = h.client.post(path(operation, context), content=b'{"text": "\xff\xfe\x80"}', headers=unreadable)

    assert problem(unread) == (400, "INVALID_REQUEST")
    declared = CONTRACT.operation("POST", path(operation, context))
    assert declared is not None
    assert "400" in declared.spec["responses"], sorted(declared.spec["responses"])
    assert model.requests == []
    assert run(h, alice, "redact").status_code == 200  # the one operation of this minute was not used up


# -- The order of the limits (TXT-02) --------------------------------------------------------------------------------


def test_the_callers_minute_is_one_for_every_operation_and_both_contexts(make_harness: Callable[..., Harness]) -> None:
    """TXT-02: an organization is no way around the caller's own limit, and neither is another operation."""
    model = ScriptedChatModel()
    h = make_harness({"nlp_calls_per_user_per_minute": 1}, chat_model=model)
    alice, bob = member(h), member(h, "user_bob")
    assert run(h, alice, "redact").status_code == 200
    for context in CONTEXTS:
        for operation in MORE:
            refused = run(h, alice, operation, context)
            assert problem(refused) == (429, "RATE_LIMITED"), (operation, context)
            assert 1 <= int(refused.headers["Retry-After"]) <= 60
    assert model.requests == []  # nothing past the limit reached the model
    assert run(h, bob, "redact", "organization").status_code == 200  # theirs is their own
    h.clock.advance(minutes=1)
    assert run(h, alice, "redact").status_code == 200


def test_an_operation_with_no_free_place_is_refused_and_uses_no_quota(make_harness: Callable[..., Harness]) -> None:
    """TXT-02: the place among the operations in flight comes before the caller's minute."""
    h = make_harness({"nlp_calls_per_user_per_minute": 1, "nlp_max_concurrent_runs": 1})
    alice = member(h)
    in_flight = h.container.nlp.service._in_flight
    assert in_flight.acquire(blocking=False)  # another operation is in flight
    try:
        for context in CONTEXTS:
            for operation in MORE:
                refused = run(h, alice, operation, context)
                assert problem(refused) == (429, "RATE_LIMITED"), (operation, context)
                assert refused.headers["Retry-After"] == "1"
    finally:
        in_flight.release()
    assert run(h, alice, "summarize").status_code == 200


def test_the_models_own_limits_and_budgets_hold_for_a_text_operation(make_harness: Callable[..., Harness]) -> None:
    """TXT-02, LLM-15: each call passes the limits of the model, and its tokens are counted under a feature of the
    pack's own, where the page that shows the day's tokens reads them."""
    limited = make_harness({"llm_calls_per_user_per_minute": 1})
    alice = member(limited)
    assert run(limited, alice, "summarize").status_code == 200
    assert problem(run(limited, alice, "classify")) == (429, "RATE_LIMITED")

    spent = make_harness({"llm_tokens_per_user_per_day": 10})
    bob = member(spent, "user_bob")
    assert run(spent, bob, "summarize", "organization").status_code == 200
    assert run(spent, bob, "redact").status_code == 200  # redaction asks no model
    refused = run(spent, bob, "translate")
    assert problem(refused) == (429, "BUDGET_EXCEEDED")
    assert int(refused.headers["Retry-After"]) > 60
    used = spent.client.get(f"{API}/llm/usage", headers=bob).json()
    assert [feature["feature"] for feature in used["features"]] == ["nlp.summarize"]
    assert used["used"] == used["features"][0]["used"] > 10


# -- What a failure answers (TXT-04) ---------------------------------------------------------------------------------


@both_contexts
@every_model_operation
def test_a_refusal_of_the_model_is_a_400_that_says_so(
    make_harness: Callable[..., Harness], operation: str, context: str
) -> None:
    """TXT-04: the request is what was declined; it is not asked again."""
    model = ScriptedChatModel(says("I cannot help with that.", StopReason.REFUSAL))
    h = make_harness(chat_model=model)
    refused = run(h, member(h), operation, context)
    assert problem(refused) == (400, "INVALID_REQUEST")
    assert refused.json()["detail"] == REFUSED
    assert len(model.requests) == 1


def test_a_text_longer_than_the_model_reads_is_the_models_400(make_harness: Callable[..., Harness]) -> None:
    """TXT-02, LLM-12: LLM_MAX_INPUT_CHARACTERS holds for a text operation as for every call."""
    h = make_harness({"llm_max_input_characters": 300})
    assert problem(run(h, member(h), "summarize")) == (400, "CONTEXT_TOO_LONG")


@every_model_operation
def test_an_answer_that_fails_the_check_twice_is_a_503_that_returns_nothing_of_it(
    make_harness: Callable[..., Harness], operation: str
) -> None:
    """TXT-04, TXT-06: asked once more, then the pack's error; whole or an error. A translation that was cut is not
    asked for again, since a model would shorten it: it is the error at once."""
    unusable = says("ocelot-answer", StopReason.MAX_TOKENS)
    model = ScriptedChatModel(unusable, unusable)
    h = make_harness(chat_model=model)
    failed = run(h, member(h), operation)
    assert problem(failed) == (503, "DEPENDENCY_UNAVAILABLE")
    assert failed.json()["detail"] == (UNFINISHED if operation == "translate" else UNUSABLE)
    assert "ocelot" not in failed.text
    assert len(model.requests) == (1 if operation == "translate" else 2)


def test_an_empty_translation_is_asked_for_once_more_and_then_is_a_503(make_harness: Callable[..., Harness]) -> None:
    """TXT-04: what is wrong with it is not its length, so a second try can mend it."""
    model = ScriptedChatModel(says(""), says(""))
    h = make_harness(chat_model=model)
    failed = run(h, member(h), "translate")
    assert problem(failed) == (503, "DEPENDENCY_UNAVAILABLE")
    assert failed.json()["detail"] == UNUSABLE
    assert len(model.requests) == 2


def test_a_second_answer_that_passes_the_check_is_the_answer(make_harness: Callable[..., Harness]) -> None:
    """TXT-04."""
    model = ScriptedChatModel(says('{"label": "closed"}'), says('{"label": "hours"}'))
    h = make_harness(chat_model=model)
    answer = run(h, member(h), "classify").json()
    assert (answer["labels"], answer["run"]["calls"], answer["run"]["input_tokens"]) == (["hours"], 2, 20)


def test_a_whole_number_no_number_holds_is_an_answer_that_cannot_be_used(make_harness: Callable[..., Harness]) -> None:
    """TXT-04: JSON sets no limit to the digits of a whole number, and a text can make a model write four hundred of
    them. That is an answer that failed its check, a 503 like any other and never a failure of the application; the
    largest whole number that a number holds is returned as it was written."""
    fields = [{"name": "total", "type": "number"}, {"name": "items", "type": "integer"}]
    huge = "1" + "0" * 400
    most = 2**1023
    model = ScriptedChatModel(
        says(f'{{"total": {huge}, "items": 1}}'),
        says(f'{{"total": 1, "items": {huge}}}'),
        says(f'{{"total": {most}, "items": {most}}}'),
    )
    h = make_harness(chat_model=model)
    alice = member(h)

    failed = run(h, alice, "extract", fields=fields)
    kept = run(h, alice, "extract", fields=fields)

    assert problem(failed) == (503, "DEPENDENCY_UNAVAILABLE")
    assert failed.json()["detail"] == UNUSABLE
    assert huge not in failed.text
    assert kept.status_code == 200
    assert kept.json()["values"] == {"total": most, "items": most}
    assert len(model.requests) == 3


@every_model_operation
def test_a_provider_that_fails_is_a_503(make_harness: Callable[..., Harness], operation: str) -> None:
    """TXT-04."""
    h = make_harness(chat_model=ScriptedChatModel(DependencyUnavailableError()))
    assert problem(run(h, member(h), operation)) == (503, "DEPENDENCY_UNAVAILABLE")


def test_a_long_text_whose_part_fails_returns_nothing_of_the_parts_before(
    make_harness: Callable[..., Harness],
) -> None:
    """TXT-04, LLM-15: whole or an error, and what the first part used stays counted."""
    model = ScriptedChatModel(says("The first part."), DependencyUnavailableError())
    h = make_harness(chat_model=model)
    alice = member(h)
    long_text = "\n\n".join(["A paragraph about the office. " * 240] * 3)  # three parts of about 7,400 characters
    failed = run(h, alice, "summarize", text=long_text)
    assert problem(failed) == (503, "DEPENDENCY_UNAVAILABLE")
    assert "The first part." not in failed.text
    used = h.client.get(f"{API}/llm/usage", headers=alice).json()
    assert [(feature["feature"], feature["used"]) for feature in used["features"]] == [("nlp.summarize", 15)]


def test_a_request_that_runs_out_of_time_is_a_503_that_says_so(make_harness: Callable[..., Harness]) -> None:
    """TXT-02: one deadline over all the calls of a request."""

    class Seconds:
        now = 0.0

        def __call__(self) -> float:
            return self.now

    seconds = Seconds()

    def slow(_: ChatRequest) -> ChatResult:
        seconds.now += 500.0
        return says("")  # asked again, and by then the time is gone

    model = ScriptedChatModel(slow)
    h = make_harness(chat_model=model)
    h.container.nlp.service._monotonic = seconds
    late = run(h, member(h), "summarize")
    assert problem(late) == (503, "DEPENDENCY_UNAVAILABLE")
    assert late.json()["detail"] == OUT_OF_TIME
    assert [sent.timeout_seconds for sent in model.requests] == [80.0]


@every_model_operation
def test_without_a_model_an_operation_is_a_503_that_names_the_setting_and_redaction_still_works(
    make_harness: Callable[..., Harness], operation: str
) -> None:
    """TXT-01, ENV-02: the pack has no mode of its own; ``LLM_MODE=disabled`` leaves the rest of the API working."""
    h = make_harness({"llm_mode": "disabled", "nlp_calls_per_user_per_minute": 1})
    alice = member(h)
    refused = run(h, alice, operation)
    assert problem(refused) == (503, "NOT_CONFIGURED")
    assert "LLM_MODE" in refused.json()["detail"]
    assert h.client.get(f"{API}/nlp/languages", headers=alice).status_code == 200
    assert run(h, alice, "redact").status_code == 200  # and the refusal used nothing of the minute
    assert h.client.get(f"{API}/ready").status_code == 200


# -- Redaction (TXT-05) ----------------------------------------------------------------------------------------------

PRIVATE = {
    "email": "ada.lovelace@example.com",
    "card": "4111 1111 1111 1111",
    "iban": "DE89 3704 0044 0532 0130 00",
    "phone": "+44 20 7946 0958",
    "ip": "192.0.2.1",
}
LETTER = (
    f"{TEXT}\nWrite to {PRIVATE['email']} or call {PRIVATE['phone']}. The card {PRIVATE['card']} was charged, the "
    f"refund goes to {PRIVATE['iban']}, and the order came from {PRIVATE['ip']}."
)


def test_redaction_replaces_what_it_finds_and_counts_it(harness: Harness) -> None:
    """TXT-05: a mark where each match stood, and how many of each kind; only the kinds that were asked for."""
    alice = member(harness)
    everything = run(harness, alice, "redact", text=LETTER).json()
    assert everything["counts"] == dict.fromkeys(NO_COUNTS, 1)
    assert everything["text"].endswith(
        "Write to [email] or call [phone]. The card [card] was charged, the refund goes to [iban], and the order "
        "came from [ip]."
    )
    some = run(harness, alice, "redact", "organization", text=LETTER, kinds=["email", "ip"]).json()
    assert some["counts"] == NO_COUNTS | {"email": 1, "ip": 1}
    assert PRIVATE["card"] in some["text"]
    assert PRIVATE["email"] not in some["text"]


@every_model_operation
def test_with_redact_the_model_is_sent_none_of_what_was_taken_out(
    make_harness: Callable[..., Harness], operation: str
) -> None:
    """TXT-05: the text is redacted before it leaves the process, and the answer says what was taken out."""
    model = ScriptedChatModel(says(GOOD[operation]))
    h = make_harness(chat_model=model)
    answer = run(h, member(h), operation, text=LETTER, redact=True)
    assert answer.status_code == 200
    assert answer.json()["removed"] == dict.fromkeys(NO_COUNTS, 1)
    (sent,) = model.requests
    given = "\n".join([sent.system or "", *(message.text for message in sent.messages), str(sent.output_schema)])
    for value in PRIVATE.values():
        assert value not in given
    for kind in PRIVATE:
        assert f"[{kind}]" in given


# -- Logs (TXT-06) ---------------------------------------------------------------------------------------------------


def test_no_log_line_holds_a_text_a_label_a_field_or_an_answer(
    make_harness: Callable[..., Harness], caplog: pytest.LogCaptureFixture
) -> None:
    """TXT-06: whatever the outcome, the request's own line included."""
    bad = says('{"label": "ocelot-answer", "wombat_field": 1}')
    steps: list[Step] = [says("ocelot-answer"), bad, bad, bad, bad, says("ocelot-answer", StopReason.REFUSAL)]
    h = make_harness(chat_model=ScriptedChatModel(*steps))
    alice = member(h)
    text = f"{TEXT} zanzibar-text ada@example.com"
    with caplog.at_level(logging.DEBUG):
        statuses = [
            run(h, alice, "summarize", text=text).status_code,
            run(h, alice, "classify", text=text, labels=[{"name": "quokka-label"}, {"name": "other"}]).status_code,
            run(h, alice, "extract", text=text, fields=[{"name": "wombat_field"}]).status_code,
            run(h, alice, "translate", text=text).status_code,
            run(h, alice, "redact", text=text).status_code,
            run(h, alice, "classify", text=text, labels=[{"name": "quokka-label"}]).status_code,
        ]
    assert statuses == [200, 503, 503, 400, 200, 422]
    said = [record.getMessage() for record in caplog.records]
    said += [repr(value) for record in caplog.records for value in vars(record).values()]
    assert said
    for secret in ("zanzibar", "quokka", "wombat", "ocelot", "ada@example.com"):
        assert not [line for line in said if secret in line.lower()], secret
