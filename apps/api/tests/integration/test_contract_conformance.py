"""Every operation of the OpenAPI document answers as the document says (DEC-007, API-02).

Each documented operation is requested with representative input, signed in, signed out, and invalid, and
every response must match packages/contracts/openapi.json: a declared status, the declared content type
(errors are application/problem+json), a body that validates against the declared schema. The same check
runs on every response of the whole test session (tests/conftest.py), so a status or error code that a
test provokes anywhere and the document does not declare also fails the run.

At the end of a full run the session also fails a declared (operation, status) pair that no response answered
(API-08). The tests at the end of this file answer the statuses every operation of a kind can give, across every
operation of the document that declares them, a generated module's included: 403 to a session someone else started,
503 while the identity provider's keys cannot be read, 422 for input the operation cannot accept, 400 for a cursor a
list cannot read, and 429 past the user's write limit.
"""

from __future__ import annotations

import json
import re
import time
import uuid  # pack:stripe
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse
from uuid import uuid4  # pack:assistant

import httpx
import pytest
from svix.webhooks import Webhook

from app.kernel.errors import DependencyUnavailableError
from app.kernel.notices import Notice, NoticeKind  # pack:notifications
from app.kernel.tenancy import Role, VerifiedIdentity
from app.modules.identity.adapters.clerk import ClerkWebhookVerifier
from app.modules.identity.domain import ExternalMembership
from tests.conftest import Harness, TokenTableVerifier
from tests.integration.test_billing import event_payload, make_pro, sign  # pack:stripe
from tests.integration.test_platform import SVIX_SECRET
from tests.integration.test_write_limit import NOT_COUNTED
from tests.openapi_contract import RECORDS, Contract, Operation, Record

pytestmark = pytest.mark.db

CONTRACT = Contract()
ORG = "org_acme"
OTHER_ORG = "org_other"
UNKNOWN = "00000000-0000-4000-8000-000000000000"
# One user writes through every module: each module `pnpm new:module` generated adds four counted writes.
SETTINGS = {"diagnostics_operator_ids": "user_a", "writes_per_user_per_minute": 600}
SETTINGS["api_keys_enabled"] = True  # pack:api-keys


class Sweep:
    """Sends requests through the harness, checks each response against the document, and remembers which
    operations were requested and which statuses came back."""

    def __init__(self, harness: Harness) -> None:
        self.harness = harness
        self.answered: dict[tuple[str, str], set[int]] = {}

    def __call__(self, method: str, path: str, expect: int, **kwargs: Any) -> httpx.Response:
        response = self.harness.client.request(method, path, **kwargs)
        record = Record(
            method,
            urlparse(str(response.request.url)).path,
            response.status_code,
            response.headers.get("content-type", ""),
            response.content,
            {name.lower(): value for name, value in response.headers.items()},
        )
        assert CONTRACT.conformance(record) == [], (method, path, response.status_code, response.text[:300])
        assert response.status_code == expect, (method, path, response.status_code, response.text[:300])
        operation = CONTRACT.operation(method, record.path)
        assert operation is not None, f"{method} {path} is not an operation of the document"
        self.answered.setdefault((operation.method, operation.template), set()).add(response.status_code)
        return response


@pytest.fixture
def sweep(make_harness: Any) -> Sweep:
    h: Harness = make_harness(SETTINGS, identity_webhook_verifier=ClerkWebhookVerifier(SVIX_SECRET))
    h.directory.set("user_a", [ExternalMembership(ORG, Role.ADMIN)])
    h.directory.set("user_b", [ExternalMembership(OTHER_ORG, Role.MEMBER)])
    return Sweep(h)


def test_every_operation_answers_as_the_document_says_when_signed_in(sweep: Sweep) -> None:
    h = sweep.harness
    a = h.login("user_a")
    b = h.login("user_b")
    api = "/api/v1"

    sweep("GET", f"{api}/health", 200)
    sweep("GET", f"{api}/ready", 200)
    sweep("GET", f"{api}/me", 200, headers=a)
    sweep("GET", f"{api}/entitlement", 200, headers=a)  # pack:stripe
    sweep("GET", f"{api}/orgs/{ORG}/entitlement", 200, headers=a)  # pack:stripe

    personal = sweep("POST", f"{api}/projects", 201, json={"name": "one"}, headers=a).json()["id"]
    sweep("GET", f"{api}/projects?limit=1", 200, headers=a)
    sweep("DELETE", f"{api}/projects/{personal}", 204, headers=a)
    shared = sweep("POST", f"{api}/orgs/{ORG}/projects", 201, json={"name": "two"}, headers=a).json()["id"]
    sweep("GET", f"{api}/orgs/{ORG}/projects", 200, headers=a)
    sweep("DELETE", f"{api}/orgs/{ORG}/projects/{shared}", 204, headers=a)

    # pack:stripe:start
    sweep("GET", f"{api}/billing/status", 200, headers=a)
    sweep("POST", f"{api}/billing/portal", 409, headers=a)  # no billing account yet
    sweep(
        "POST",
        f"{api}/billing/checkout",
        200,
        json={"plan": "pro_monthly"},
        headers={**a, "Idempotency-Key": uuid.uuid4().hex},
    )
    sweep("POST", f"{api}/billing/portal", 200, headers=a)
    sweep("POST", f"{api}/billing/sync", 200, headers=a)
    sweep("GET", f"{api}/pro/insight", 403, headers=a)
    sweep("GET", f"{api}/orgs/{ORG}/pro/insight", 403, headers=a)
    customer = make_pro(h, "user_a")
    sweep("GET", f"{api}/pro/insight", 200, headers=a)
    sweep("GET", f"{api}/orgs/{ORG}/pro/insight", 200, headers=a)

    # pack:stripe:end
    sweep("POST", f"{api}/llm/check", 200, headers=a)  # pack:llm
    sweep("GET", f"{api}/llm/usage", 200, headers=a)  # pack:llm
    # pack:websearch:start
    query = {"query": "x"}
    sweep("POST", f"{api}/websearch", 200, json=query, headers=a)
    sweep("POST", f"{api}/orgs/{ORG}/websearch", 200, json=query, headers=a)
    # pack:websearch:end
    # pack:rerank:start
    documents = {"query": "x", "documents": ["x", "y"]}
    sweep("POST", f"{api}/rerank", 200, json=documents, headers=a)
    sweep("POST", f"{api}/orgs/{ORG}/rerank", 200, json=documents, headers=a)
    # pack:rerank:end
    # pack:ocr:start
    sweep("GET", f"{api}/ocr", 200, headers=a)
    sweep("GET", f"{api}/orgs/{ORG}/ocr", 200, headers=a)
    # pack:ocr:end
    # pack:scrape:start
    page = {"url": "https://example.com/article"}
    for scrape in (f"{api}/scrape", f"{api}/orgs/{ORG}/scrape"):
        sweep("POST", scrape, 200, json=page, headers=a)
        sweep("POST", f"{scrape}/pages", 200, json=page, headers=a)
    # pack:scrape:end
    # pack:scholar:start
    for scholar in (f"{api}/scholar", f"{api}/orgs/{ORG}/scholar"):
        works = sweep("POST", f"{scholar}/search", 200, json={"query": "x"}, headers=a).json()["results"]
        sweep("POST", f"{scholar}/lookup", 200, json={"doi": works[0]["doi"]}, headers=a)
        # The works go to the citations as the search returned them, every part of each.
        sweep("POST", f"{scholar}/citations", 200, json={"works": works, "style": "bibtex"}, headers=a)
    sweep("POST", f"{api}/scholar/lookup", 404, json={"doi": "10.5555/missing"}, headers=a)
    # pack:scholar:end
    # pack:notifications:start
    h.container.kernel.notice_kinds.register([NoticeKind("tests.happened", "Something happened")])
    reader = h.context("user_a").user_id
    h.container.kernel.notifier.notify(Notice(user_id=reader, kind="tests.happened", title="t", key="tests.happened:1"))
    notice = sweep("GET", f"{api}/notifications", 200, headers=a).json()["items"][0]["id"]
    sweep("POST", f"{api}/notifications/{notice}/read", 200, headers=a)
    sweep("POST", f"{api}/notifications/read-all", 200, json={"up_to": notice}, headers=a)
    sweep("GET", f"{api}/notifications/preferences", 200, headers=a)
    sweep("PUT", f"{api}/notifications/preferences/tests.happened", 200, json={"enabled": False}, headers=a)
    sweep("POST", f"{api}/notifications/{UNKNOWN}/read", 404, headers=a)
    sweep("POST", f"{api}/notifications/read-all", 404, json={"up_to": UNKNOWN}, headers=a)
    sweep("PUT", f"{api}/notifications/preferences/tests.nobody", 404, json={"enabled": True}, headers=a)
    # pack:notifications:end
    # pack:audit:start
    backwards = {"format": "csv", "since": "2026-02-01T00:00:00Z", "until": "2026-01-01T00:00:00Z"}
    for log in (f"{api}/audit-log", f"{api}/orgs/{ORG}/audit-log"):
        sweep("GET", f"{log}?limit=1", 200, headers=a)
        sweep("POST", f"{log}/export", 200, json={"format": "jsonl"}, headers=a)
        sweep("POST", f"{log}/export", 400, json=backwards, headers=a)
    sweep("GET", f"{api}/orgs/{OTHER_ORG}/audit-log", 404, headers=a)
    sweep("POST", f"{api}/orgs/{OTHER_ORG}/audit-log/export", 404, json={"format": "csv"}, headers=a)
    # pack:audit:end
    # pack:outgoing-webhooks:start
    # The default mode is mock: a delivery is recorded and nothing is sent.
    subscription = {"url": "https://example.com/hooks", "events": ["project.created"]}
    for hooks in (f"{api}/webhook-endpoints", f"{api}/orgs/{ORG}/webhook-endpoints"):
        created = sweep("POST", hooks, 201, json=subscription, headers=a).json()["id"]
        endpoint = f"{hooks}/{created}"
        sweep("GET", hooks, 200, headers=a)
        sweep("POST", endpoint, 200, json={**subscription, "enabled": True, "revision": 1}, headers=a)
        sweep("POST", endpoint, 409, json={**subscription, "revision": 2}, headers=a)
        sweep("POST", f"{endpoint}/secret", 200, headers=a)
        sweep("POST", f"{endpoint}/rotate-secret", 200, json={"version": 1}, headers=a)
        sweep("POST", f"{endpoint}/rotate-secret", 409, json={"version": 1}, headers=a)  # the second of two who saw 1
        unreadable = {**a, "Content-Type": "application/json"}
        sweep("POST", f"{endpoint}/rotate-secret", 400, content=b'{"version": "\xff"}', headers=unreadable)
        delivery = sweep("POST", f"{endpoint}/test", 200, headers=a).json()["id"]
        sweep("GET", f"{endpoint}/deliveries", 200, headers=a)
        sweep("POST", f"{endpoint}/deliveries/{delivery}/redeliver", 200, headers=a)
        sweep("DELETE", endpoint, 204, headers=a)
    # pack:outgoing-webhooks:end
    sweep("GET", f"{api}/diagnostics/access", 200, headers=a)
    sweep("GET", f"{api}/diagnostics/integrations", 200, headers=a)
    sweep("POST", f"{api}/diagnostics/integrations/database/check", 200, headers=a)
    # pack:backoffice:start
    for path in ("outbox", "outbox/dead-events", "job-runs", "migrations"):
        sweep("GET", f"{api}/backoffice/{path}", 200, headers=a)
    # pack:backoffice:end

    # pack:files:start
    for base in (api, f"{api}/orgs/{ORG}"):
        declared = {"name": "a.txt", "media_type": "text/plain", "size_bytes": 5}
        created = sweep("POST", f"{base}/files", 201, json=declared, headers=a).json()
        upload = created["upload"]
        file = f"{base}/files/{created['file']['id']}"
        sweep("POST", f"{file}/complete", 409, headers=a)  # the bytes have not arrived
        sweep("POST", f"{file}/download", 409, headers=a)  # nor is the upload completed
        address = urlparse(upload["url"])  # the local store's signed route, which is outside the document
        assert h.client.put(f"{address.path}?{address.query}", content=b"hello", headers=upload["headers"]).is_success
        sweep("POST", f"{file}/complete", 200, headers=a)
        sweep("GET", f"{base}/files", 200, headers=a)
        sweep("GET", file, 200, headers=a)
        sweep("GET", f"{file}/text", 200, headers=a)
        sweep("POST", f"{file}/download", 200, headers=a)
        sweep("DELETE", file, 204, headers=a)
    # pack:files:end
    # pack:rag:start
    from tests.conftest import superuser_query

    for base in (api, f"{api}/orgs/{ORG}"):
        note = {"title": "Note", "text": "The office opens at nine."}
        added = sweep("POST", f"{base}/rag/documents", 201, json=note, headers=a).json()["document"]
        one = f"{base}/rag/documents/{added['id']}"
        sweep("GET", f"{base}/rag/documents", 200, headers=a)
        sweep("GET", one, 200, headers=a)
        sweep("POST", f"{base}/rag/search", 200, json={"query": "office"}, headers=a)
        sweep("POST", f"{base}/rag/answer", 200, json={"question": "When does the office open?"}, headers=a)
        fail = "UPDATE app.rag_documents SET status = 'failed', code = 'embedding_failed' WHERE id = %s"
        superuser_query(h.database_url, fail, (added["id"],))
        sweep("POST", f"{one}/retry", 200, headers=a)
        sweep("DELETE", one, 204, headers=a)
        # pack:scrape:start
        sweep("POST", f"{base}/rag/pages", 201, json={"url": "https://example.com/article"}, headers=a)
        # pack:scrape:end
    # pack:rag:end
    # pack:assistant:start
    for base, headers in ((f"{api}/assistant/conversations", a), (f"{api}/orgs/{ORG}/assistant/conversations", a)):
        conversation = sweep("POST", base, 201, headers=headers).json()["id"]
        sweep("GET", f"{base}?limit=1", 200, headers=headers)
        sweep("GET", f"{base}/{conversation}", 200, headers=headers)
        question = {"id": str(uuid4()), "text": "What is new?"}
        sweep("POST", f"{base}/{conversation}/messages", 200, json=question, headers=headers)
        sweep("POST", f"{base}/{conversation}/messages", 409, json=question, headers=headers)  # sent already
        sweep("GET", f"{base}/{conversation}/messages", 200, headers=headers)
        sweep("DELETE", f"{base}/{conversation}", 204, headers=headers)
        sweep("GET", f"{base}/{conversation}", 404, headers=headers)
        sweep("POST", f"{base}/{conversation}/messages", 404, json=question, headers=headers)

    # pack:assistant:end
    # pack:app-search:start
    for search in (f"{api}/search", f"{api}/orgs/{ORG}/search"):
        sweep("POST", search, 200, json={"query": "one"}, headers=a)
    # pack:app-search:end
    # pack:nlp:start
    words = "The office opens at nine and closes at five on every working day of the year. " * 6
    text_operations = {
        "summarize": {},
        "classify": {"labels": [{"name": "hours"}, {"name": "other"}]},
        "extract": {"fields": [{"name": "opens"}]},
        "translate": {"target": "de"},
        "redact": {},
    }
    sweep("GET", f"{api}/nlp/languages", 200, headers=a)
    for base in (f"{api}/nlp", f"{api}/orgs/{ORG}/nlp"):
        for operation, more in text_operations.items():
            sweep("POST", f"{base}/{operation}", 200, json={"text": words, **more}, headers=a)
    # pack:nlp:end
    # pack:feature-flags:start
    sweep("GET", f"{api}/feature-flags", 200, headers=a)
    sweep("GET", f"{api}/orgs/{ORG}/feature-flags", 200, headers=a)
    # pack:feature-flags:end
    # pack:first-steps:start
    for base in (api, f"{api}/orgs/{ORG}"):
        sweep("GET", f"{base}/first-steps", 200, headers=a)
        sweep("PUT", f"{base}/first-steps/dismissal", 200, json={"dismissed": True}, headers=a)
    # pack:first-steps:end
    # pack:import-export:start
    for base in (api, f"{api}/orgs/{ORG}"):
        sweep("GET", f"{base}/row-formats", 200, headers=a)
        sweep("GET", f"{base}/exports/projects", 200, headers=a)
        rows = {"text": "name\r\nswept\r\n"}
        sweep("POST", f"{base}/imports/projects/check", 200, json=rows, headers=a)
        sweep("POST", f"{base}/imports/projects", 201, json=rows, headers=a)
    # pack:import-export:end
    # pack:api-keys:start
    wanted_key = {"name": "sweep", "permissions": ["project:read"]}
    unreadable_key = {**a, "Content-Type": "application/json"}
    for base in (api, f"{api}/orgs/{ORG}"):
        made = sweep("POST", f"{base}/api-keys", 201, json=wanted_key, headers=a).json()["id"]
        sweep("GET", f"{base}/api-keys", 200, headers=a)
        sweep("DELETE", f"{base}/api-keys/{made}", 204, headers=a)
        sweep("DELETE", f"{base}/api-keys/{made}", 404, headers=a)  # revoked already
        sweep("POST", f"{base}/api-keys", 400, content=b'{"name": "\xff"}', headers=unreadable_key)
    # pack:api-keys:end
    # `pnpm new:module` adds the requests of each module it generates above the marker below.
    # new:module:sweep

    # pack:stripe:start
    event = event_payload(customer)
    sweep(
        "POST",
        f"{api}/webhooks/stripe",
        200,
        content=event,
        headers={"Stripe-Signature": sign(event), "Content-Type": "application/json"},
    )
    sweep(
        "POST",
        f"{api}/webhooks/stripe",
        400,
        content=b"{}",
        headers={"Stripe-Signature": "t=1,v1=bad", "Content-Type": "application/json"},
    )
    # pack:stripe:end
    organization = json.dumps({"type": "organization.deleted", "data": {"id": "org_gone", "deleted": True}}).encode()
    signed = _clerk_signed(organization)
    sweep("POST", f"{api}/webhooks/clerk", 200, content=organization, headers=signed)
    sweep("POST", f"{api}/webhooks/clerk", 400, content=organization, headers={**signed, "svix-signature": "v1,AAAA"})
    report = json.dumps([{"type": "csp-violation", "body": {"effectiveDirective": "script-src-elem"}}]).encode()
    sweep("POST", f"{api}/csp-reports", 204, content=report, headers={"Content-Type": "application/reports+json"})

    # Errors a client must be able to type: 404 for an organization the caller is not in, 422, 400, 403, 409.
    sweep("GET", f"{api}/orgs/{OTHER_ORG}/projects", 404, headers=a)
    sweep("GET", f"{api}/orgs/{OTHER_ORG}/entitlement", 404, headers=a)  # pack:stripe
    sweep("GET", f"{api}/orgs/{OTHER_ORG}/pro/insight", 404, headers=a)  # pack:stripe
    sweep("POST", f"{api}/orgs/{OTHER_ORG}/projects", 404, json={"name": "x"}, headers=a)
    sweep("DELETE", f"{api}/orgs/{OTHER_ORG}/projects/{UNKNOWN}", 404, headers=a)
    sweep("DELETE", f"{api}/projects/{UNKNOWN}", 404, headers=a)
    sweep("POST", f"{api}/llm/check", 404, headers=b)  # pack:llm
    # pack:rag:start
    foreign = f"{api}/orgs/{OTHER_ORG}/rag"
    sweep("GET", f"{foreign}/documents", 404, headers=a)
    sweep("POST", f"{foreign}/documents", 404, json={"title": "x", "text": "x"}, headers=a)
    for base in (f"{api}/rag", foreign):
        sweep("GET", f"{base}/documents/{UNKNOWN}", 404, headers=a)
        sweep("DELETE", f"{base}/documents/{UNKNOWN}", 404, headers=a)
        sweep("POST", f"{base}/documents/{UNKNOWN}/retry", 404, headers=a)
    sweep("POST", f"{foreign}/search", 404, json={"query": "x"}, headers=a)
    sweep("POST", f"{foreign}/answer", 404, json={"question": "x"}, headers=a)
    # pack:scrape:start
    sweep("POST", f"{foreign}/pages", 404, json=page, headers=a)
    # pack:scrape:end
    # pack:rag:end
    sweep("POST", f"{api}/orgs/{OTHER_ORG}/websearch", 404, json={"query": "x"}, headers=a)  # pack:websearch
    # pack:rerank:start
    sweep("POST", f"{api}/orgs/{OTHER_ORG}/rerank", 404, json={"query": "x", "documents": ["x"]}, headers=a)
    # pack:rerank:end
    sweep("POST", f"{api}/orgs/{OTHER_ORG}/search", 404, json={"query": "one"}, headers=a)  # pack:app-search
    sweep("GET", f"{api}/orgs/{OTHER_ORG}/feature-flags", 404, headers=a)  # pack:feature-flags
    sweep("GET", f"{api}/orgs/{OTHER_ORG}/ocr", 404, headers=a)  # pack:ocr
    # pack:first-steps:start
    sweep("GET", f"{api}/orgs/{OTHER_ORG}/first-steps", 404, headers=a)
    sweep("PUT", f"{api}/orgs/{OTHER_ORG}/first-steps/dismissal", 404, json={"dismissed": True}, headers=a)
    # pack:first-steps:end
    # pack:nlp:start
    for operation, more in text_operations.items():
        sweep("POST", f"{api}/orgs/{OTHER_ORG}/nlp/{operation}", 404, json={"text": words, **more}, headers=a)
    # pack:nlp:end
    # pack:import-export:start
    sweep("GET", f"{api}/orgs/{OTHER_ORG}/row-formats", 404, headers=a)
    sweep("GET", f"{api}/orgs/{OTHER_ORG}/exports/projects", 404, headers=a)
    for imports in ("/check", ""):
        sweep("POST", f"{api}/orgs/{OTHER_ORG}/imports/projects{imports}", 404, json={"text": "name\r\n"}, headers=a)
    # pack:import-export:end
    # pack:scrape:start
    sweep("POST", f"{api}/orgs/{OTHER_ORG}/scrape", 404, json=page, headers=a)
    sweep("POST", f"{api}/orgs/{OTHER_ORG}/scrape/pages", 404, json=page, headers=a)
    # pack:scrape:end
    # pack:scholar:start
    for operation, body in (
        ("search", {"query": "x"}),
        ("lookup", {"doi": "10.5555/mock.overview"}),
        ("citations", {"works": [{"id": "x"}], "style": "apa"}),
    ):
        sweep("POST", f"{api}/orgs/{OTHER_ORG}/scholar/{operation}", 404, json=body, headers=a)
    # pack:scholar:end
    # pack:api-keys:start
    sweep("GET", f"{api}/orgs/{OTHER_ORG}/api-keys", 404, headers=a)
    sweep("POST", f"{api}/orgs/{OTHER_ORG}/api-keys", 404, json=wanted_key, headers=a)
    sweep("DELETE", f"{api}/orgs/{OTHER_ORG}/api-keys/{UNKNOWN}", 404, headers=a)
    # pack:api-keys:end
    sweep("GET", f"{api}/diagnostics/integrations", 404, headers=b)
    sweep("POST", f"{api}/diagnostics/integrations/database/check", 404, headers=b)
    # pack:backoffice:start
    for path in ("outbox", "outbox/dead-events", "job-runs", "migrations"):
        sweep("GET", f"{api}/backoffice/{path}", 404, headers=b)
    sweep("GET", f"{api}/backoffice/outbox/dead-events?cursor=!!!", 400, headers=a)
    sweep("GET", f"{api}/backoffice/outbox/dead-events?limit=0", 422, headers=a)
    # pack:backoffice:end
    sweep("GET", f"{api}/projects?cursor=!!!", 400, headers=a)
    sweep("POST", f"{api}/projects", 422, json={}, headers=a)
    sweep("GET", f"{api}/projects?limit=0", 422, headers=a)
    # pack:stripe:start
    sweep("POST", f"{api}/billing/checkout", 422, json={"plan": "pro_monthly"}, headers=a)  # no Idempotency-Key
    # pack:stripe:end
    sweep("POST", f"{api}/diagnostics/integrations/nope/check", 422, headers=a)

    covered = {key for key, statuses in sweep.answered.items() if any(200 <= s < 300 for s in statuses)}
    documented = {(op.method, op.template) for op in CONTRACT.operations}
    assert documented - covered == set(), "operations of the document this test never saw succeed"


def _clerk_signed(payload: bytes) -> dict[str, str]:
    message_id = f"msg_{time.time_ns()}"
    now = int(time.time())
    signature = Webhook(SVIX_SECRET).sign(message_id, datetime.fromtimestamp(now, UTC), payload.decode())
    return {
        "svix-id": message_id,
        "svix-timestamp": str(now),
        "svix-signature": signature,
        "content-type": "application/json",
    }


def test_every_operation_that_needs_a_session_answers_401_as_a_problem(sweep: Sweep) -> None:
    open_routes = {
        "/api/v1/health",
        "/api/v1/ready",
        "/api/v1/webhooks/stripe",  # pack:stripe
        "/api/v1/webhooks/clerk",
        "/api/v1/csp-reports",
    }
    for operation in CONTRACT.operations:
        if operation.template in open_routes:
            continue
        path = operation.template.replace("{org_id}", ORG).replace("{project_id}", UNKNOWN).replace("{key}", "database")
        path = path.replace("{conversation_id}", UNKNOWN)  # pack:assistant
        response = sweep(operation.method, path, 401, json={} if operation.method == "POST" else None)
        assert response.headers["content-type"] == "application/problem+json"
        assert response.json()["code"] == "UNAUTHENTICATED"
    seen = {key for key, statuses in sweep.answered.items() if 401 in statuses}
    assert {t for _, t in seen} == {op.template for op in CONTRACT.operations} - open_routes


def test_an_unavailable_identity_provider_answers_503_as_a_problem(sweep: Sweep) -> None:
    h = sweep.harness
    h.directory.set("user_c", [ExternalMembership("org_c", Role.MEMBER)])
    h.directory.available = False
    response = sweep("GET", "/api/v1/orgs/org_c/projects", 503, headers=h.login("user_c"))
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["code"] == "DEPENDENCY_UNAVAILABLE"


def test_the_clerk_webhook_answers_503_as_a_problem_until_it_has_a_signing_secret(make_harness: Any) -> None:
    h: Harness = make_harness()
    response = Sweep(h)(
        "POST", "/api/v1/webhooks/clerk", 503, content=b"{}", headers={"Content-Type": "application/json"}
    )
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["code"] == "NOT_CONFIGURED"


def test_the_harness_records_every_response_for_the_check_at_the_end_of_the_session(harness: Harness) -> None:
    before = len(RECORDS)
    response = harness.client.get("/api/v1/me", headers=harness.login("user_a"))
    assert [(r.method, r.path, r.status, r.content_type) for r in RECORDS[before:]] == [
        ("GET", "/api/v1/me", 200, "application/json")
    ]
    assert RECORDS[-1].body == response.content


# -- The statuses every operation of a kind can give, across the document ------------------------------------------
# Each test below takes its operations from the committed document, so an operation a module adds is requested too.


def _schema(schema: Mapping[str, Any]) -> Mapping[str, Any]:
    """A parameter's schema, its reference followed."""
    while "$ref" in schema:
        target: Any = CONTRACT.document
        for part in schema["$ref"].removeprefix("#/").split("/"):
            target = target[part]
        schema = target
    return schema


def _parameters(operation: Operation, where: str) -> dict[str, Mapping[str, Any]]:
    """The operation's parameters in the path, the query or the headers, with their schemas."""
    return {p["name"]: _schema(p.get("schema", {})) for p in operation.spec.get("parameters", []) if p["in"] == where}


def _accepted(name: str, schema: Mapping[str, Any]) -> str:
    """A path value the parameter accepts: the organization of the sweep's users, an item no one has, or the first
    value of a list."""
    if name == "org_id":
        return ORG
    if schema.get("format") == "uuid":
        return UNKNOWN
    if "enum" in schema:
        return str(schema["enum"][0])
    return "x"


def _refused(schema: Mapping[str, Any]) -> Any:
    """A value the parameter's schema refuses, or None when none can be written in a URL."""
    for branch in schema.get("anyOf", [schema]):
        if branch.get("format") == "uuid":
            return "not-a-uuid"
        if "enum" in branch:
            return "not-one-of-them"
        if "maxLength" in branch:
            return "x" * (branch["maxLength"] + 1)
        if "minimum" in branch:
            return branch["minimum"] - 1
    return None


def _refusals(operation: Operation, where: str) -> dict[str, Any]:
    """A refused value for each of the operation's parameters in ``where`` whose schema refuses one."""
    found = {name: _refused(schema) for name, schema in _parameters(operation, where).items()}
    return {name: value for name, value in found.items() if value is not None}


def _path(operation: Operation, values: Mapping[str, Any] | None = None) -> str:
    """The operation's path, each parameter given its value in ``values`` or one it accepts."""
    accepted = {name: _accepted(name, schema) for name, schema in _parameters(operation, "path").items()}
    given = {**accepted, **(values or {})}
    return re.sub(r"\{([^}]+)\}", lambda found: str(given[found.group(1)]), operation.template)


def _body(operation: Operation) -> dict[str, Any]:
    """A JSON body that no schema of the document accepts when the operation needs one (every request schema has a
    required property), and none otherwise."""
    return {"json": {}} if operation.spec.get("requestBody", {}).get("required") else {}


def _declaring(status: str) -> list[Operation]:
    """The operations that need a session and declare ``status``."""
    return [op for op in CONTRACT.operations if op.spec.get("security") and status in op.spec["responses"]]


def test_every_operation_that_needs_a_session_refuses_one_someone_else_started_with_403(sweep: Sweep) -> None:
    """An impersonation or an actor token carries a valid token, so it is refused as a decision about the caller, before
    any route of its own runs, unless CLERK_ALLOW_IMPERSONATION is true."""
    started_by_support = sweep.harness.login("user_a", actor="user_support")
    protected = [op for op in CONTRACT.operations if op.spec.get("security")]
    assert protected
    for operation in protected:
        response = sweep(operation.method, _path(operation), 403, **_body(operation), headers=started_by_support)
        assert response.json()["code"] == "FORBIDDEN"


class UnreadableSigningKeys(TokenTableVerifier):
    """Clerk's signing keys cannot be read (an outage): ``ClerkSessionVerifier`` then refuses to judge any token."""

    def verify(self, token: str) -> VerifiedIdentity:
        raise DependencyUnavailableError("Authentication is temporarily unavailable.")


def test_every_operation_that_needs_a_session_answers_503_while_tokens_cannot_be_verified(make_harness: Any) -> None:
    h: Harness = make_harness(SETTINGS, verifier=UnreadableSigningKeys())
    outage = Sweep(h)
    protected = [op for op in CONTRACT.operations if op.spec.get("security")]
    assert protected
    for operation in protected:
        response = outage(operation.method, _path(operation), 503, **_body(operation), headers=h.login("user_a"))
        assert response.json()["code"] == "DEPENDENCY_UNAVAILABLE"


def test_every_operation_that_takes_input_answers_422_for_input_it_cannot_accept(sweep: Sweep) -> None:
    """Each parameter a URL can carry gets a value its schema refuses, a required header is left out, and a required
    body is an empty object, from a caller every other check lets through. An operation with neither gets a header its
    schema refuses."""
    a = sweep.harness.login("user_a")
    validated = _declaring("422")
    assert validated
    for operation in validated:
        refused, query, body = _refusals(operation, "path"), _refusals(operation, "query"), _body(operation)
        headers = a if refused or query or body else {**a, **_refusals(operation, "header")}
        response = sweep(operation.method, _path(operation, refused), 422, params=query, **body, headers=headers)
        assert response.json()["code"] == "VALIDATION_FAILED"


def test_every_list_answers_400_for_a_cursor_it_cannot_read(sweep: Sweep) -> None:
    a = sweep.harness.login("user_a")
    lists = [op for op in _declaring("400") if "cursor" in _parameters(op, "query")]
    assert lists
    for operation in lists:
        response = sweep(operation.method, _path(operation), 400, params={"cursor": "!!!"}, headers=a)
        assert response.json()["code"] == "INVALID_REQUEST"


# pack:api-keys:start
def test_every_operation_that_takes_a_key_answers_429_past_the_keys_limit(make_harness: Any) -> None:
    """A read is not counted against the writes of a user; a key's requests are counted against the key (KEY-08)."""
    h: Harness = make_harness({**SETTINGS, "api_keys_requests_per_key_per_minute": 1})
    h.directory.set("user_a", [ExternalMembership(ORG, Role.ADMIN)])
    limited = Sweep(h)
    a = h.login("user_a")
    keyed = [op for op in CONTRACT.operations if {"apiKeyAuth": []} in op.spec.get("security", [])]
    assert keyed
    for operation in keyed:
        keys = f"/api/v1/orgs/{ORG}/api-keys" if "{org_id}" in operation.template else "/api/v1/api-keys"
        grantable = h.client.get(keys, headers=a).json()["permissions"]
        key = h.client.post(keys, json={"name": "sweep", "permissions": grantable}, headers=a).json()["key"]
        bearer = {"Authorization": f"Bearer {key}"}
        assert h.client.request(operation.method, _path(operation), headers=bearer).status_code == 200  # spends it
        response = limited(operation.method, _path(operation), 429, headers=bearer)
        assert response.json()["code"] == "RATE_LIMITED"


# pack:api-keys:end
def test_every_counted_write_answers_429_past_the_users_write_limit(make_harness: Any) -> None:
    """WRITES_PER_USER_PER_MINUTE counts every write of a user, whatever its outcome, before the route resolves a
    context or reads its body (test_write_limit.py lists the writes it does not count)."""
    h: Harness = make_harness({**SETTINGS, "writes_per_user_per_minute": 1})
    h.directory.set("user_a", [ExternalMembership(ORG, Role.ADMIN)])
    limited = Sweep(h)
    a = h.login("user_a")
    counted = [op for op in _declaring("429") if op.method != "GET" and (op.method, op.template) not in NOT_COUNTED]
    assert counted
    first = counted[0]
    assert h.client.request(first.method, _path(first), **_body(first), headers=a).status_code != 429  # spends it
    for operation in counted:
        response = limited(operation.method, _path(operation), 429, **_body(operation), headers=a)
        assert response.json()["code"] == "RATE_LIMITED"
