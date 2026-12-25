"""The rerank providers' adapters (RRK-01, RRK-03, RRK-04, RRK-05): what each provider receives, what of its answer is
an order, how its errors are told apart, which calls are sent again, and that neither the key, the query nor a
document is ever written down.

Every call goes to a stub on the loopback address or to a fake transport: the evidence is mocked, and what the
providers really answer is taken from their documentation (docs/limitations.md).
"""

from __future__ import annotations

import logging
import time
import traceback
from collections.abc import Callable, Iterator
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from app.kernel.errors import (
    BudgetExceededError,
    DependencyUnavailableError,
    DomainError,
    InvalidRequestError,
    ProviderRejectedError,
)
from app.modules.rerank.adapters import (
    CohereReranker,
    CompatibleReranker,
    JinaReranker,
    MockReranker,
    VoyageReranker,
)
from app.modules.rerank.adapters import http as adapter_http
from app.modules.rerank.domain import MAX_DOCUMENTS, MAX_QUERY_LENGTH, Ranked
from tests.stub_server import Recorded, stub_server

KEY = "canary-rerank-key-not-real-000"
QUERY = "CANARYQUERY what a neighbour is ill with"
DOCUMENTS = (
    "CANARYDOCUMENT the first passage of a private letter",
    "CANARYDOCUMENT the second passage of a private letter",
    "CANARYDOCUMENT the third passage of a private letter",
)
BEST_FIRST = (Ranked(2, 0.95), Ranked(0, 0.3), Ranked(1, 0.01))
OWN_URL = "http://127.0.0.1:7997"  # a server of one's own, on this machine

RERANKERS = {
    "cohere": CohereReranker,
    "voyage": VoyageReranker,
    "jina": JinaReranker,
    "compatible": CompatibleReranker,
}
HOSTED = ("cohere", "voyage", "jina")
MODELS = {"cohere": "rerank-v5.0-pro", "voyage": "rerank-3", "jina": "jina-reranker-v3.5", "compatible": ""}
PATHS = {"cohere": "/v2/rerank", "voyage": "/v1/rerank", "jina": "/v1/rerank", "compatible": "/rerank"}

# What each provider's reference shows of an answer, with the scores of ``BEST_FIRST``.
COHERE_ANSWER = {
    "results": [
        {"index": 2, "relevance_score": 0.95},
        {"index": 0, "relevance_score": 0.3},
        {"index": 1, "relevance_score": 0.01},
    ],
    "id": "07734bd2-2473-4f07-94e1-0d9f0e6843cf",
    "meta": {"api_version": {"version": "2"}, "billed_units": {"search_units": 1}},
}
VOYAGE_ANSWER = {
    "object": "list",
    "data": [
        {"relevance_score": 0.95, "index": 2},
        {"relevance_score": 0.3, "index": 0},
        {"relevance_score": 0.01, "index": 1},
    ],
    "model": "rerank-3",
    "usage": {"total_tokens": 26},
}
JINA_ANSWER = {
    "model": "jina-reranker-v3.5",
    "object": "list",
    "usage": {"total_tokens": 30},
    "results": [
        {"index": 2, "relevance_score": 0.95},
        {"index": 0, "relevance_score": 0.3},
        {"index": 1, "relevance_score": 0.01},
    ],
}
INFINITY_ANSWER = {
    "object": "rerank",
    "results": [
        {"relevance_score": 0.95, "index": 2, "document": None},
        {"relevance_score": 0.3, "index": 0, "document": None},
        {"relevance_score": 0.01, "index": 1, "document": None},
    ],
    "model": "mixedbread-ai/mxbai-rerank-xsmall-v1",
    "usage": {"prompt_tokens": 30, "total_tokens": 30},
    "id": "infinity-1",
    "created": 1_798_200_000,
}
VLLM_ANSWER = {
    "id": "rerank-1",
    "model": "BAAI/bge-reranker-base",
    "usage": {"total_tokens": 56},
    "results": [
        {"index": 2, "document": {"text": "repeated although it was not asked for"}, "relevance_score": 0.95},
        {"index": 0, "document": {"text": "repeated although it was not asked for"}, "relevance_score": 0.3},
        {"index": 1, "document": {"text": "repeated although it was not asked for"}, "relevance_score": 0.01},
    ],
}
ANSWERS: dict[str, Any] = {
    "cohere": COHERE_ANSWER,
    "voyage": VOYAGE_ANSWER,
    "jina": JINA_ANSWER,
    "compatible": INFINITY_ANSWER,
}


def answer_with(provider: str, items: list[Any]) -> dict[str, Any]:
    """The provider's answer, with ``items`` as its list."""
    name = "data" if provider == "voyage" else "results"
    return {**ANSWERS[provider], name: items}


def reranker(provider: str, url: str = "https://rerank.invalid", **options: Any) -> Any:
    """An adapter for ``url`` that waits for nothing between attempts."""
    options = {"sleep": lambda _s: None, "jitter": lambda delay: delay, **options}
    return RERANKERS[provider](
        api_key=options.pop("api_key", KEY),
        model=options.pop("model", MODELS[provider]),
        timeout_seconds=options.pop("timeout", 10.0),
        base_url=url,
        **options,
    )


class Streaming(httpx.MockTransport):
    """A fake transport whose answers are streams, as a server's are: the adapter reads the bytes as they arrive."""

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        response = super().handle_request(request)
        if not response.is_stream_consumed:
            return response
        return httpx.Response(response.status_code, headers=response.headers, stream=httpx.ByteStream(response.content))


def answering(provider: str, handler: Callable[[httpx.Request], httpx.Response], **options: Any) -> Any:
    """An adapter whose client answers through ``handler``."""
    built = reranker(provider, **options)
    built._client = httpx.Client(
        base_url="https://rerank.invalid",
        headers=built._client.headers,
        transport=Streaming(handler),
    )
    return built


def fails(provider: str, response: Callable[[], httpx.Response], **options: Any) -> tuple[DomainError, int]:
    """The error a call raises when every answer is ``response``, and how many requests were made."""
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return response()

    with pytest.raises(DomainError) as raised:
        answering(provider, handler, **options).rerank(QUERY, DOCUMENTS)
    return raised.value, calls


def request_for(provider: str, **options: Any) -> Recorded:
    """The one request a call makes."""
    with stub_server(lambda _r: (200, ANSWERS[provider])) as stub:
        assert reranker(provider, stub.url, **options).rerank(QUERY, DOCUMENTS) == BEST_FIRST
    [request] = stub.requests
    return request


# -- What is sent, and what an answer becomes (RRK-01) --------------------------------------------------------------


@pytest.mark.parametrize("provider", RERANKERS)
def test_an_answer_becomes_the_order_of_what_was_sent(provider: str) -> None:
    """RRK-01: each adapter gives one ``Ranked`` for each document, best first, whatever its provider calls them."""
    with stub_server(lambda _r: (200, ANSWERS[provider])) as stub:
        built = reranker(provider, stub.url)
        assert built.rerank(QUERY, DOCUMENTS) == BEST_FIRST
    assert (built.name, built.model) == (provider, MODELS[provider])


@pytest.mark.parametrize("provider", RERANKERS)
def test_the_key_goes_in_a_header_and_the_texts_in_the_body(provider: str) -> None:
    """RRK-01, RRK-05: a ``POST``, so that nothing of the call is in an address."""
    request = request_for(provider)
    assert (request.method, request.path) == ("POST", PATHS[provider])
    assert request.headers["authorization"] == f"Bearer {KEY}"
    assert request.headers["content-type"] == "application/json"
    assert request.headers["accept-encoding"] == "identity"  # an answer is not to be compressed
    assert (request.json()["query"], request.json()["documents"]) == (QUERY, list(DOCUMENTS))


def test_what_cohere_is_sent() -> None:
    """Every document is ranked: no ``top_n``. Cohere cuts a document longer than its model reads by itself."""
    assert request_for("cohere").json() == {"model": "rerank-v5.0-pro", "query": QUERY, "documents": list(DOCUMENTS)}


def test_what_voyage_is_sent() -> None:
    """No ``top_k``; ``truncation`` asks Voyage to cut what is longer than its model reads instead of refusing it."""
    assert request_for("voyage").json() == {
        "model": "rerank-3",
        "query": QUERY,
        "documents": list(DOCUMENTS),
        "return_documents": False,
        "truncation": True,
    }


def test_what_jina_is_sent() -> None:
    """No ``top_n``; Jina repeats the documents in its answer unless it is asked not to."""
    assert request_for("jina").json() == {
        "model": "jina-reranker-v3.5",
        "query": QUERY,
        "documents": list(DOCUMENTS),
        "return_documents": False,
    }


class TestAServerOfOnesOwn:
    def test_what_it_is_sent(self) -> None:
        """RRK-01: the request Infinity and vLLM both take, without a model where none is named."""
        request = request_for("compatible")
        assert request.json() == {"query": QUERY, "documents": list(DOCUMENTS), "return_documents": False}

    def test_a_model_is_named_when_one_is_configured(self) -> None:
        body = request_for("compatible", model="BAAI/bge-reranker-v2-m3").json()
        assert body["model"] == "BAAI/bge-reranker-v2-m3"

    def test_no_key_means_no_header(self) -> None:
        """RRK-01: a server of one's own may ask for no key."""
        assert "authorization" not in request_for("compatible", api_key=None).headers

    def test_the_path_is_added_to_the_address_given(self) -> None:
        """A server that keeps its routes under a prefix (Infinity's ``--url-prefix``, vLLM's ``/v1``) is given with
        it."""
        with stub_server(lambda _r: (200, INFINITY_ANSWER)) as stub:
            reranker("compatible", f"{stub.url}/v1").rerank(QUERY, DOCUMENTS)
            reranker("compatible", f"{stub.url}/v1/").rerank(QUERY, DOCUMENTS)
        assert [request.path for request in stub.requests] == ["/v1/rerank", "/v1/rerank"]

    @pytest.mark.parametrize(
        "answer",
        [
            INFINITY_ANSWER,
            VLLM_ANSWER,
            VOYAGE_ANSWER,
            [{"index": 2, "score": 0.95}, {"index": 0, "score": 0.3}, {"index": 1, "score": 0.01}],
        ],
        ids=["Infinity", "vLLM", "a list named data", "a bare list with score"],
    )
    def test_the_answers_such_servers_document_are_read(self, answer: Any) -> None:
        """Design §5: the list under ``results`` or ``data`` or alone, the score as ``relevance_score`` or ``score``."""
        with stub_server(lambda _r: (200, answer)) as stub:
            assert reranker("compatible", stub.url).rerank(QUERY, DOCUMENTS) == BEST_FIRST


@pytest.mark.parametrize(
    ("provider", "host"),
    [("cohere", "api.cohere.com"), ("voyage", "api.voyageai.com"), ("jina", "api.jina.ai")],
)
def test_a_hosted_provider_is_called_at_its_own_address(provider: str, host: str) -> None:
    """RRK-01: the address written in the code, unless another is given in its place."""
    built = RERANKERS[provider](api_key=KEY, model=MODELS[provider], timeout_seconds=10.0)
    assert (built._client.base_url.scheme, built._client.base_url.host) == ("https", host)
    assert built._client.follow_redirects is False
    built.close()


@pytest.mark.parametrize("provider", HOSTED)
def test_another_address_takes_the_place_of_the_providers_own(provider: str) -> None:
    """RERANK_BASE_URL: a gateway in front of the provider is given without the provider's path."""
    with stub_server(lambda _r: (200, ANSWERS[provider])) as stub:
        reranker(provider, f"{stub.url}/gateway").rerank(QUERY, DOCUMENTS)
    assert [request.path for request in stub.requests] == [f"/gateway{PATHS[provider]}"]


@pytest.mark.parametrize("provider", HOSTED)
def test_a_hosted_provider_reads_only_the_answer_its_reference_shows(provider: str) -> None:
    """RRK-04: another provider's shape is not this one's answer."""
    other = VOYAGE_ANSWER if provider != "voyage" else COHERE_ANSWER
    raised, calls = fails(provider, lambda: httpx.Response(200, json=other))
    assert (type(raised), calls) == (DependencyUnavailableError, 1)
    bare = [{"index": 0, "relevance_score": 0.5}, {"index": 1, "relevance_score": 0.4}, {"index": 2, "score": 0.1}]
    raised, calls = fails(provider, lambda: httpx.Response(200, json=bare))
    assert (type(raised), calls) == (DependencyUnavailableError, 1)


@pytest.mark.parametrize("provider", RERANKERS)
def test_nothing_to_rank_is_no_call(provider: str) -> None:
    """Design §5, only empty documents: nothing is sent, so nothing is paid for."""
    calls = 0

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json=answer_with(provider, []))

    assert answering(provider, handler).rerank(QUERY, []) == ()
    assert calls == 0


# What may be sent where (RRK-01), for the adapters and for the settings alike (tests/unit/test_rerank_settings.py).
# The rule decides each case itself. Three kinds are answered differently by the interpreters this runs on: of an IPv4
# address written as an IPv6 one, ``is_loopback`` says False before Python 3.12.4 and True since; an address with a
# bracket outside its place has the host ``::1`` to ``urlsplit`` up to 3.12.7 at least and is an error to 3.12.13; and
# a space before an address is dropped by ``urlsplit`` since 3.11.4 and makes it no address before.
TAKEN_ADDRESSES = [
    "https://rerank.internal.example",
    "https://rerank.internal.example:8443/v1",
    "HTTPS://Rerank.Internal.Example/v1",
    "https://10.0.0.5",
    "http://127.0.0.1:7997",
    "http://127.255.255.254:7997",  # all of 127.0.0.0/8
    "http://localhost:7997/v1",
    "HTTP://LOCALHOST:7997",  # a scheme and a host have no case
    "http://LocalHost",
    "http://[::1]:7997",
    "http://[0:0:0:0:0:0:0:1]:7997",  # ::1 written in full
]
REFUSED_ADDRESSES = {
    "another machine by its address": "http://10.0.0.5:7997",
    "another machine of a home network": "http://192.168.1.20",
    "another machine by its name": "http://rerank.internal.example",
    "a public name": "http://example.com/v1",
    "every address of this machine": "http://0.0.0.0:7997",
    "localhost with a trailing dot": "http://localhost.:7997",
    "an address with a trailing dot": "http://127.0.0.1.:7997",
    "a name that only starts like localhost": "http://localhost.example.com",
    "an IPv4 address written as an IPv6 one": "http://[::ffff:127.0.0.1]:7997",
    "the same in hexadecimal": "http://[::ffff:7f00:1]:7997",
    "the loopback with a zone": "http://[::1%25lo0]:7997",
    "a bracket before a name": "http://[::1].example.com:7997",
    "a bracket after a name": "http://prefix[::1]:7997",
    "a bracket before a name over https": "https://[::1].example.com",
    "a user name": "http://someone@127.0.0.1:7997",
    "a user name over https": "https://someone@rerank.internal.example",
    "an address after a user name that looks like one": "http://127.0.0.1@10.0.0.5:7997",
    "a port that is no number": "http://127.0.0.1:port",
    "a port written with a zero before it": "http://127.0.0.1:07997",
    "an empty port": "http://127.0.0.1:",
    "a port out of range": "http://127.0.0.1:70000",
    "no host": "http://:7997",
    "another scheme": "ftp://127.0.0.1",
    "no scheme": "127.0.0.1:7997",
    "a name and a port without a scheme": "localhost:7997",
    "nothing": "",
    # What urlsplit drops or keeps differently from one release to another, refused before it is asked.
    "a space before the address": " http://127.0.0.1:7997",
    "a space before an https address": " https://rerank.internal.example",
    "a space after the address": "https://rerank.internal.example ",
    "a tab inside the host": "http://127.0.0.1\t.example.com:7997",
    "a line break inside the host": "https://rerank.internal\n.example",
    "a line break at the end": "https://rerank.internal.example\n",
    "a control character": "https://rerank.internal.example\x00",
    "a name in another script": "https://r\u00e9rank.internal.example",
    "a host in full-width letters": "http://\uff4c\uff4f\uff43\uff41\uff4c\uff48\uff4f\uff53\uff54:7997",
    "a port in other digits": "http://127.0.0.1:\u0667\u0669\u0669\u0667",
    "a query": "https://rerank.internal.example/v1?key=value",
    "an empty query": "https://rerank.internal.example?",
    "a fragment": "https://rerank.internal.example/v1#part",
    "a backslash before a user name": "http://127.0.0.1\\@10.0.0.5:7997",
    # A host that is no address although it has the shape of one: the client that would be built for it refuses it.
    "four numbers that are no IPv4 address": "https://10.0.0.256",
    "an IPv4 address written with zeros": "https://127.000.000.001/v1",
    "a bracketed host that is no IPv6 address": "https://[v1.::1]",
}


class TestTheAddress:
    """RRK-01: ``https``, except to this machine. The settings refuse the same; an application with settings of its
    own is held to it here. Which host is this machine is the rule's to say, so that one address is not taken by one
    Python release and refused by another."""

    @pytest.mark.parametrize("url", REFUSED_ADDRESSES.values(), ids=REFUSED_ADDRESSES)
    def test_an_address_that_is_not_https_or_this_machine_is_refused(self, url: str) -> None:
        assert adapter_http.may_be_sent(url) is False
        with pytest.raises(ValueError, match="https") as refused:
            reranker("compatible", url)
        assert not url or url not in str(refused.value)

    @pytest.mark.parametrize("provider", HOSTED)
    def test_a_hosted_providers_adapter_is_held_to_it_too(self, provider: str) -> None:
        with pytest.raises(ValueError, match="https"):
            reranker(provider, "http://rerank.internal.example")

    @pytest.mark.parametrize("url", TAKEN_ADDRESSES)
    def test_https_anywhere_and_http_to_this_machine_are_taken(self, url: str) -> None:
        assert adapter_http.may_be_sent(url) is True
        reranker("compatible", url).close()

    def test_an_http_address_is_not_sent_to_the_proxy_the_environment_names(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """RRK-01, RRK-05: an ``http`` address is this machine's; through a proxy the key, the query and the documents
        would cross the network in clear text."""
        with (
            stub_server(lambda _r: (502, {})) as proxy,
            stub_server(lambda _r: (200, ANSWERS["compatible"])) as own,
        ):
            for name in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
                monkeypatch.setenv(name, proxy.url)
            for name in ("NO_PROXY", "no_proxy"):
                monkeypatch.delenv(name, raising=False)
            assert reranker("compatible", own.url).rerank(QUERY, DOCUMENTS) == BEST_FIRST
        assert (len(own.requests), proxy.requests) == (1, [])

    @pytest.mark.parametrize(
        ("url", "read"),
        [("https://rerank.internal.example", True), ("HTTPS://rerank.internal.example", True), (OWN_URL, False)],
    )
    def test_only_an_https_address_reads_the_environments_proxy(self, url: str, read: bool) -> None:
        """An ``https`` address keeps the operator's proxy, which can only tunnel it."""
        assert reranker("compatible", url)._client.trust_env is read

    @pytest.mark.parametrize(
        ("host", "this_machine"),
        [
            ("localhost", True),
            ("127.0.0.1", True),
            ("127.8.9.10", True),
            ("::1", True),
            ("localhost.", False),
            ("::ffff:127.0.0.1", False),
            ("::ffff:7f00:1", False),
            ("::1%lo0", False),
            ("::127.0.0.1", False),
            ("126.255.255.255", False),
            ("128.0.0.1", False),
            ("10.0.0.5", False),
            ("127.1", False),
            ("0177.0.0.1", False),
            ("localhost.localdomain", False),
            ("", False),
        ],
    )
    def test_which_host_is_this_machine(self, host: str, this_machine: bool) -> None:
        """Decided by the rule: the name ``localhost``, 127.0.0.0/8, and ``::1`` alone."""
        assert adapter_http._is_this_machine(host) is this_machine


# -- Refusals (RRK-03) ----------------------------------------------------------------------------------------------

STATUSES = [
    (400, InvalidRequestError, 1),  # a request the provider would not read: too long for its model, for one
    (413, InvalidRequestError, 1),
    (422, InvalidRequestError, 1),
    (401, ProviderRejectedError, 1),
    (403, ProviderRejectedError, 1),
    (404, ProviderRejectedError, 1),  # the model, or the address
    (405, ProviderRejectedError, 1),
    (402, BudgetExceededError, 1),  # the plan
    (429, DependencyUnavailableError, 3),  # not accepted: asked again
    (503, DependencyUnavailableError, 3),
    (500, DependencyUnavailableError, 1),  # perhaps run, and billed: not asked again
    (502, DependencyUnavailableError, 1),
    (504, DependencyUnavailableError, 1),
    (418, DependencyUnavailableError, 1),
]


@pytest.mark.parametrize("provider", RERANKERS)
@pytest.mark.parametrize(("status", "error", "calls"), STATUSES)
def test_what_each_status_means(provider: str, status: int, error: type[DomainError], calls: int) -> None:
    """RRK-03: a used-up plan is a budget error, not an outage; a refused key is the operator's to mend; and only an
    answer that says the request was not accepted (429, 503) is followed by another request."""
    body = {"message": QUERY, "detail": QUERY, "error": QUERY}
    raised, made = fails(provider, lambda: httpx.Response(status, json=body))
    assert (type(raised), made) == (error, calls)


def test_a_used_up_plan_says_when_to_try_again() -> None:
    """RRK-03: in an hour, since no provider says when its plan has room again."""
    raised, _ = fails("cohere", lambda: httpx.Response(402, json={"message": "Maximum payment reached"}))
    assert isinstance(raised, BudgetExceededError)
    assert raised.retry_after_seconds == 3_600
    assert "payment" not in raised.public_message  # never the provider's words


@pytest.mark.parametrize(
    ("status", "error"),
    [(498, InvalidRequestError), (499, DependencyUnavailableError), (501, DependencyUnavailableError)],
)
def test_coheres_own_statuses(status: int, error: type[DomainError]) -> None:
    """498 is a request with a word Cohere refuses: the caller's to change, not an outage."""
    raised, made = fails("cohere", lambda: httpx.Response(status, json={"message": QUERY}))
    assert (type(raised), made) == (error, 1)


@pytest.mark.parametrize(
    ("status", "code", "error", "calls"),
    [
        (400, "INPUT_TOKEN_LIMIT_EXCEEDED", InvalidRequestError, 1),
        (400, "INPUT_MODEL_NOT_FOUND", ProviderRejectedError, 1),  # RERANK_MODEL, under a 400: the operator's to mend
        (401, "AUTH_INVALID_API_KEY", ProviderRejectedError, 1),
        (402, "AUTHZ_CREDIT_LIMIT_REACHED", BudgetExceededError, 1),
        (402, "AUTHZ_INSUFFICIENT_BALANCE", BudgetExceededError, 1),
        (403, "AUTHZ_RESOURCE_LIMIT_EXCEEDED", BudgetExceededError, 1),  # the plan's limit, under a 403
        (403, "AUTHZ_SOMETHING_ELSE", ProviderRejectedError, 1),
        (404, "RESOURCE_NOT_FOUND", ProviderRejectedError, 1),
        (409, "CONFLICT_RESOURCE_BUSY", DependencyUnavailableError, 1),
        (429, "RATE_REQUEST_LIMIT_EXCEEDED", DependencyUnavailableError, 3),
        (503, "SERVICE_UNAVAILABLE", DependencyUnavailableError, 3),
        (504, "SERVICE_TIMEOUT", DependencyUnavailableError, 1),
    ],
)
def test_what_each_of_jinas_codes_means(status: int, code: str, error: type[DomainError], calls: int) -> None:
    """RRK-03: Jina names each refusal with a code. A plan's limit also comes as a 403, and a model it does not know
    as a 400: neither is what the status alone would say."""
    body = {"detail": QUERY, "code": code, "request_id": "r-1", "errors": []}
    raised, made = fails("jina", lambda: httpx.Response(status, json=body))
    assert (type(raised), made) == (error, calls)


def test_jinas_code_is_what_the_log_line_names(caplog: pytest.LogCaptureFixture) -> None:
    """The short code only: the provider's sentence can quote what was sent."""
    caplog.set_level(logging.WARNING)
    body = {"detail": f"refused {QUERY}", "code": "INPUT_TOKEN_LIMIT_EXCEEDED"}
    fails("jina", lambda: httpx.Response(400, json=body))
    [record] = [record for record in caplog.records if record.message == "rerank_request_failed"]
    assert (record.provider, record.reason, record.http_status) == ("jina", "INPUT_TOKEN_LIMIT_EXCEEDED", 400)


# -- An answer that is no order (RRK-04) ----------------------------------------------------------------------------

# The list a provider answers with for three documents, as the bytes of its JSON: ``NaN`` and ``Infinity`` are no
# JSON, and Python reads them all the same.
LYING_LISTS = {
    "an index out of range": b'[{"index":0,"S":0.9},{"index":1,"S":0.5},{"index":3,"S":0.1}]',
    "an index below zero": b'[{"index":0,"S":0.9},{"index":1,"S":0.5},{"index":-1,"S":0.1}]',
    "one index twice": b'[{"index":0,"S":0.9},{"index":1,"S":0.5},{"index":1,"S":0.1}]',
    "one missing": b'[{"index":0,"S":0.9},{"index":2,"S":0.5}]',
    "no results": b"[]",
    "one too many": b'[{"index":0,"S":0.9},{"index":1,"S":0.5},{"index":2,"S":0.1},{"index":2,"S":0.1}]',
    "a score that is not a number": b'[{"index":0,"S":NaN},{"index":1,"S":0.5},{"index":2,"S":0.1}]',
    "an endless score": b'[{"index":0,"S":Infinity},{"index":1,"S":0.5},{"index":2,"S":0.1}]',
    "an endless score below": b'[{"index":0,"S":0.9},{"index":1,"S":0.5},{"index":2,"S":-Infinity}]',
    "a score too large to be one": b'[{"index":0,"S":1e999},{"index":1,"S":0.5},{"index":2,"S":0.1}]',
    "a score that is a string": b'[{"index":0,"S":"0.9"},{"index":1,"S":0.5},{"index":2,"S":0.1}]',
    "a score that is null": b'[{"index":0,"S":null},{"index":1,"S":0.5},{"index":2,"S":0.1}]',
    "a score that is true": b'[{"index":0,"S":true},{"index":1,"S":0.5},{"index":2,"S":0.1}]',
    "no score": b'[{"index":0},{"index":1,"S":0.5},{"index":2,"S":0.1}]',
    "an index that is a string": b'[{"index":"0","S":0.9},{"index":1,"S":0.5},{"index":2,"S":0.1}]',
    "an index that is a fraction": b'[{"index":0.0,"S":0.9},{"index":1,"S":0.5},{"index":2,"S":0.1}]',
    "no index": b'[{"S":0.9},{"index":1,"S":0.5},{"index":2,"S":0.1}]',
    "a result that is no object": b'[{"index":0,"S":0.9},{"index":1,"S":0.5},"2"]',
    "a list that is none": b"null",
    "a list that is an object": b'{"0":{"index":0,"S":0.9}}',
}


def lying_answer(provider: str, items: bytes) -> bytes:
    name = b"data" if provider == "voyage" else b"results"
    return b'{"model":"m","' + name + b'":' + items.replace(b'"S"', b'"relevance_score"') + b"}"


@pytest.mark.parametrize("provider", RERANKERS)
@pytest.mark.parametrize("items", LYING_LISTS.values(), ids=LYING_LISTS)
def test_an_answer_that_is_no_order_of_what_was_sent_is_the_providers_failure(
    provider: str, items: bytes, caplog: pytest.LogCaptureFixture
) -> None:
    """RRK-04: an index out of range, twice or missing, or a score that is not a finite number, is never a wrong
    order. It is not asked for again either: the call was answered, and may have been billed."""
    caplog.set_level(logging.WARNING)
    content = lying_answer(provider, items)
    raised, calls = fails(provider, lambda: httpx.Response(200, content=content))
    assert (type(raised), calls) == (DependencyUnavailableError, 1)
    [record] = [record for record in caplog.records if record.message == "rerank_request_failed"]
    assert (record.provider, record.reason) == (provider, "unexpected_answer")


# -- Calls: one deadline, which are sent again, bounded answers (RRK-03) --------------------------------------------


class TestCalls:
    """What every adapter's calls share. A call is paid for, so it is sent again only when the provider surely did not
    accept it: the connection failed before the request was sent, or the answer was 429 or 503."""

    @pytest.mark.parametrize("error", [httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout])
    def test_a_connection_that_failed_before_the_request_was_sent_is_tried_again(
        self, error: type[httpx.TransportError]
    ) -> None:
        """RRK-03: nothing was sent, so nothing can have been billed."""
        calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            if calls < 3:
                raise error("refused", request=request)
            return httpx.Response(200, json=COHERE_ANSWER)

        assert answering("cohere", handler).rerank(QUERY, DOCUMENTS) == BEST_FIRST
        assert calls == 3

    def test_a_provider_that_cannot_be_reached_is_an_outage_after_two_retries(self) -> None:
        calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            raise httpx.ConnectError("refused", request=request)

        with pytest.raises(DependencyUnavailableError):
            answering("voyage", handler).rerank(QUERY, DOCUMENTS)
        assert calls == 3

    @pytest.mark.parametrize(
        "error",
        [httpx.ReadTimeout, httpx.ReadError, httpx.RemoteProtocolError, httpx.WriteTimeout, httpx.WriteError],
    )
    def test_a_call_that_was_sent_and_not_answered_is_not_sent_again(self, error: type[httpx.TransportError]) -> None:
        """RRK-03, ADR-0010 G5 item 4: a call that timed out while its answer was read, or whose connection was lost
        after it left, may have been run and billed."""
        calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            raise error("lost", request=request)

        with pytest.raises(DependencyUnavailableError):
            answering("cohere", handler).rerank(QUERY, DOCUMENTS)
        assert calls == 1

    def test_an_answer_still_arriving_at_the_deadline_is_given_up_and_not_asked_for_again(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """RRK-03: the deadline is checked between the pieces of an answer."""
        now = [1_000.0]
        monkeypatch.setattr(adapter_http, "time", SimpleNamespace(monotonic=lambda: now[0], time=time.time))

        class Slow(httpx.SyncByteStream):
            def __iter__(self) -> Iterator[bytes]:
                yield b'{"results": ['
                now[0] += 11.0  # past the 10 s of the call
                yield b"]}"

        raised, calls = fails("cohere", lambda: httpx.Response(200, stream=Slow()))
        assert (type(raised), calls) == (DependencyUnavailableError, 1)

    @pytest.mark.parametrize("status", [429, 503])
    def test_a_provider_that_did_not_accept_the_call_is_asked_again(self, status: int) -> None:
        """RRK-03."""
        calls = 0

        def handler(_request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(status) if calls == 1 else httpx.Response(200, json=JINA_ANSWER)

        assert answering("jina", handler).rerank(QUERY, DOCUMENTS) == BEST_FIRST
        assert calls == 2

    @pytest.mark.parametrize(
        ("headers", "calls", "waits"),
        [
            ({"retry-after": "2"}, 3, [2.0, 2.0]),  # as long as the provider asked
            ({"retry-after": "60"}, 1, []),  # past the deadline: not waited for
            ({"retry-after": "soon"}, 3, [0.5, 1.0]),  # no guidance: longer each time
            ({}, 3, [0.5, 1.0]),
        ],
    )
    def test_the_wait_a_provider_asks_for_is_made_when_it_fits(
        self, headers: dict[str, str], calls: int, waits: list[float]
    ) -> None:
        """RRK-03: ``Retry-After`` is honoured up to the deadline, and at most two retries are made."""
        slept: list[float] = []
        _, made = fails("cohere", lambda: httpx.Response(429, headers=headers), sleep=slept.append)
        assert (made, slept) == (calls, waits)

    def test_a_wait_given_as_a_date_is_read(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """``Retry-After`` may be a date: the wait is what is left until then."""
        clock = SimpleNamespace(monotonic=lambda: 1_000.0, time=lambda: 1_798_200_000.0)  # 2026-12-25 12:00:00 UTC
        monkeypatch.setattr(adapter_http, "time", clock)
        slept: list[float] = []
        headers = {"retry-after": "Fri, 25 Dec 2026 12:00:03 GMT"}
        _, made = fails("cohere", lambda: httpx.Response(503, headers=headers), sleep=slept.append)
        assert (made, slept) == (3, [3.0, 3.0])

    def test_retries_share_one_deadline(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """RRK-03: RERANK_TIMEOUT_SECONDS bounds a call, not each of its attempts."""
        now = [1_000.0]
        monkeypatch.setattr(adapter_http, "time", SimpleNamespace(monotonic=lambda: now[0], time=time.time))
        timeouts: list[float] = []

        def handler(request: httpx.Request) -> httpx.Response:
            timeouts.append(request.extensions["timeout"]["read"])
            if len(timeouts) == 1:
                now[0] += 7.0  # the first attempt used 7 s of the 10 s
                return httpx.Response(503, headers={"retry-after": "1"})
            return httpx.Response(200, json=COHERE_ANSWER)

        def sleep(seconds: float) -> None:
            now[0] += seconds

        answering("cohere", handler, sleep=sleep).rerank(QUERY, DOCUMENTS)
        assert timeouts == [pytest.approx(10.0), pytest.approx(2.0)]

    def test_a_retry_that_cannot_fit_is_not_made(self) -> None:
        """RRK-03."""
        _, made = fails("cohere", lambda: httpx.Response(429, headers={"retry-after": "5"}))
        assert made == 3  # 5 s fits in 10 s: asked again
        _, made = fails("cohere", lambda: httpx.Response(429, headers={"retry-after": "5"}), timeout=3.0)
        assert made == 1

    @pytest.mark.parametrize(("given", "used"), [(3.0, 3.0), (25.0, 10.0), (None, 10.0)])
    def test_a_caller_with_less_time_gives_the_call_less(
        self, monkeypatch: pytest.MonkeyPatch, given: float | None, used: float
    ) -> None:
        """RRK-05: a search gives the reranker what is left of its own time, and never more than
        RERANK_TIMEOUT_SECONDS."""
        monkeypatch.setattr(adapter_http, "time", SimpleNamespace(monotonic=lambda: 1_000.0, time=time.time))
        timeouts: list[float] = []

        def handler(request: httpx.Request) -> httpx.Response:
            timeouts.append(request.extensions["timeout"]["read"])
            return httpx.Response(200, json=COHERE_ANSWER)

        answering("cohere", handler).rerank(QUERY, DOCUMENTS, timeout_seconds=given)
        assert timeouts == [used]

    @pytest.mark.parametrize(("given", "connect"), [(None, 3.0), (25.0, 3.0), (3.0, 3.0), (2.0, 2.0)])
    def test_connecting_to_one_address_has_a_bound_of_its_own(
        self, monkeypatch: pytest.MonkeyPatch, given: float | None, connect: float
    ) -> None:
        """RRK-03: the addresses of a provider's name are tried one after another, each for as long as connecting may
        take, so a silent one leaves time for the next."""
        monkeypatch.setattr(adapter_http, "time", SimpleNamespace(monotonic=lambda: 1_000.0, time=time.time))
        connects: list[float] = []

        def handler(request: httpx.Request) -> httpx.Response:
            connects.append(request.extensions["timeout"]["connect"])
            return httpx.Response(200, json=COHERE_ANSWER)

        answering("cohere", handler).rerank(QUERY, DOCUMENTS, timeout_seconds=given)
        assert connects == [connect]

    @pytest.mark.parametrize("left", [0.0, -2.0])
    def test_nothing_is_sent_with_no_time_left(self, left: float) -> None:
        """A call that could not be read to its end is not paid for."""
        calls = 0

        def handler(_request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(200, json=COHERE_ANSWER)

        with pytest.raises(DependencyUnavailableError):
            answering("cohere", handler).rerank(QUERY, DOCUMENTS, timeout_seconds=left)
        assert calls == 0

    def test_a_redirect_is_not_followed(self) -> None:
        """Design §5: a redirect would send the key, the query and the documents somewhere else."""
        with stub_server(lambda _r: (200, COHERE_ANSWER)) as elsewhere:
            raised, calls = fails(
                "cohere", lambda: httpx.Response(307, headers={"location": f"{elsewhere.url}/stolen"})
            )
        assert (type(raised), calls, elsewhere.requests) == (ProviderRejectedError, 1, [])

    @pytest.mark.parametrize("status", [200, 429])
    @pytest.mark.parametrize("encoding", ["gzip", "br", "deflate", "gzip, identity"])
    def test_a_compressed_answer_is_refused_without_being_read(self, status: int, encoding: str) -> None:
        """A few kilobytes can unpack to gigabytes before a count of bytes sees them: nothing is unpacked."""

        class MustNotBeRead(httpx.SyncByteStream):
            def __iter__(self) -> Iterator[bytes]:
                raise AssertionError("the compressed answer was read")

        raised, calls = fails(
            "cohere",
            lambda: httpx.Response(status, headers={"content-encoding": encoding}, stream=MustNotBeRead()),
        )
        assert (type(raised), calls) == (DependencyUnavailableError, 1)

    def test_an_answer_that_says_identity_is_read(self) -> None:
        def handler(_request: httpx.Request) -> httpx.Response:
            content = b'{"results":[{"index":0,"relevance_score":0.5}]}'
            return httpx.Response(200, headers={"content-encoding": "identity"}, stream=httpx.ByteStream(content))

        assert answering("cohere", handler).rerank(QUERY, DOCUMENTS[:1]) == (Ranked(0, 0.5),)

    def test_an_answer_too_large_is_not_read_whole(self) -> None:
        """Design §5, a body larger than the bound: an order of 100 documents is a few kilobytes."""
        read = 0

        class Endless(httpx.SyncByteStream):
            def __iter__(self) -> Iterator[bytes]:
                nonlocal read
                for _ in range(10_000):
                    read += 65_536
                    yield b"x" * 65_536

        raised, calls = fails("cohere", lambda: httpx.Response(200, stream=Endless()))
        assert (type(raised), calls) == (DependencyUnavailableError, 1)
        assert read <= adapter_http.MAX_RESPONSE_BYTES + 65_536

    @pytest.mark.parametrize(
        "content",
        [b"<html>not json</html>", b"", b"[" * 100_000, b'{"results": "none"}', b"[1, 2, 3]", b'"text"', b"{}", b"7"],
    )
    @pytest.mark.parametrize("provider", ["cohere", "compatible"])
    def test_an_answer_of_another_shape_is_an_outage(self, provider: str, content: bytes) -> None:
        raised, calls = fails(provider, lambda: httpx.Response(200, content=content))
        assert (type(raised), calls) == (DependencyUnavailableError, 1)

    def test_the_client_is_closed_with_the_adapter(self) -> None:
        built = reranker("cohere")
        built.close()
        assert built._client.is_closed


# -- The mock (RRK-01) ----------------------------------------------------------------------------------------------


class TestMock:
    def test_a_document_scores_by_the_share_of_the_querys_words_it_holds(self) -> None:
        """RRK-01: an order that means something, the same every time, without a key or a call."""
        mock = MockReranker()
        documents = [
            "Shipping takes three days.",
            "A REFUND is paid within ten days, how ever it was paid.",
            "Refunds: how they work, and how long they take.",
            "",
        ]
        ranking = mock.rerank("How do refunds work?", documents)
        assert ranking == (Ranked(2, 0.75), Ranked(1, 0.25), Ranked(0, 0.0), Ranked(3, 0.0))
        assert ranking == MockReranker().rerank("How do refunds work?", documents)
        assert (mock.name, mock.model) == ("mock", "shared-words")

    def test_equal_scores_stay_in_the_order_given(self) -> None:
        ranking = MockReranker().rerank("red kites", ["kites", "red", "neither", "red kites", "kites red kites"])
        assert [ranked.index for ranked in ranking] == [3, 4, 0, 1, 2]

    def test_a_word_counts_once_however_often_it_is_asked_for(self) -> None:
        """The share is of the query's distinct words."""
        assert MockReranker().rerank("kites kites KITES red", ["a kite", "kites"]) == (Ranked(1, 0.5), Ranked(0, 0.0))

    def test_a_query_without_a_word_scores_nothing(self) -> None:
        assert MockReranker().rerank("?! ... -", ["one", "two"]) == (Ranked(0, 0.0), Ranked(1, 0.0))

    def test_words_of_any_script_are_words(self) -> None:
        query, documents = (
            "O\u00f9 est l'\u00e9cole",
            ["L'\u00c9COLE est ferm\u00e9e", "\u65e5\u672c\u8a9e\u306e\u30c6\u30ad\u30b9\u30c8"],
        )
        ranking = MockReranker().rerank(query, documents)
        assert ranking == (Ranked(0, 0.75), Ranked(1, 0.0))

    def test_nothing_to_rank(self) -> None:
        assert MockReranker().rerank("anything", []) == ()

    @pytest.mark.parametrize(
        "unit", ["a", "a ", "\u0301", "e\u0301 ", "_", "\u00e9", "\U0001f468\u200d\U0001f469\u200d\U0001f467 "]
    )
    def test_its_work_grows_no_faster_than_the_text(self, unit: str) -> None:
        """The largest call: the longest query, and 100 documents of 4,000 characters, of one character repeated, of
        words, and of combining marks."""
        query = (unit * MAX_QUERY_LENGTH)[:MAX_QUERY_LENGTH]
        documents = [(unit * 4_000)[:4_000]] * MAX_DOCUMENTS
        started = time.thread_time()
        ranking = MockReranker().rerank(query, documents)
        assert time.thread_time() - started < 1.0
        assert len(ranking) == MAX_DOCUMENTS


# -- Privacy (RRK-05) -----------------------------------------------------------------------------------------------


@pytest.fixture
def log_output(caplog: pytest.LogCaptureFixture) -> Callable[[], str]:
    """Everything that is logged at DEBUG, as an operator chasing a problem would have it, but for httpx and httpcore:
    their lines name the host of each request, so an app sets both to WARNING, as this one does when it configures its
    logging (tests/unit/test_redaction.py)."""
    for library in ("httpx", "httpcore"):
        caplog.set_level(logging.WARNING, logger=library)
    caplog.set_level(logging.DEBUG)  # last: the level of the capture itself is the one that was set last
    formatter = logging.Formatter()
    # The message with its traceback, and every field a log call added.
    return lambda: "".join(f"{formatter.format(record)} {vars(record)}\n" for record in caplog.records)


@pytest.mark.parametrize("provider", RERANKERS)
def test_a_refusal_that_is_one_string_is_not_written_as_its_code(
    provider: str, log_output: Callable[[], str]
) -> None:
    """RRK-05: a body that is one JSON string in capitals can be a text of the call. A code is read where a provider
    documents one, and nowhere else."""
    built = answering(provider, lambda _r: httpx.Response(400, json="CANARYQUERY"))
    with pytest.raises(InvalidRequestError):
        built.rerank("CANARYQUERY", DOCUMENTS)
    written = log_output()
    assert "rerank_request_failed" in written
    assert "CANARYQUERY" not in written


OUTCOMES = ["success", "refused", "outage", "used up", "busy", "not reached", "not answered", "a lie", "too large"]


@pytest.mark.parametrize("provider", RERANKERS)
@pytest.mark.parametrize("outcome", OUTCOMES)
def test_neither_the_key_nor_the_query_nor_a_document_reaches_a_log_or_an_error(
    provider: str, outcome: str, log_output: Callable[[], str]
) -> None:
    """RRK-05, T-29: no log line, error or trace holds the key, the query, a document or the call's address, also
    when the provider's own words repeat them."""
    echo = f"{QUERY} {DOCUMENTS[0]} {KEY}"

    def handler(request: httpx.Request) -> httpx.Response:
        if outcome == "not reached":
            raise httpx.ConnectError(f"cannot connect to {request.url} with {echo}", request=request)
        if outcome == "not answered":
            raise httpx.ReadTimeout(f"no answer from {request.url} for {echo}", request=request)
        if outcome == "a lie":
            lie = [{"index": 7, "relevance_score": 0.5, "document": {"text": echo}}]
            return httpx.Response(200, json={**answer_with(provider, lie), "message": echo})
        if outcome == "too large":
            return httpx.Response(200, content=echo.encode() * 100_000)
        if outcome == "success":
            return httpx.Response(200, json={**ANSWERS[provider], "message": echo})
        status = {"refused": 400, "outage": 500, "used up": 402, "busy": 429}[outcome]
        body = {"message": echo, "detail": echo, "code": echo, "error": {"message": echo, "code": echo}}
        return httpx.Response(status, json=body, headers={"retry-after": echo.replace(" ", "")[:20]})

    built = answering(provider, handler)
    shown = ""
    try:
        built.rerank(QUERY, DOCUMENTS)
    except DomainError as exc:
        shown = "".join(traceback.format_exception(exc)) + str(exc) + repr(exc) + exc.public_message
    written = log_output() + shown + repr(built)
    if outcome != "success":
        assert shown
        assert "rerank_request_failed" in written
    for secret in ("CANARY", "neighbour", "private letter", KEY, "rerank.invalid"):
        assert secret not in written, f"{secret} was written for {provider}, {outcome}"
