"""What the tests of the knowledge base share: an embedding model whose calls a test can watch, break and interrupt,
files uploaded to the local store, and short requests."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any
from urllib.parse import urlsplit

from app.modules.llm.adapters import MockEmbeddingModel
from app.modules.llm.domain import EmbeddingPurpose, Embeddings
from tests.conftest import Harness, superuser_query

DOCUMENTS = "/api/v1/rag/documents"


class Embedder:
    """The adapter of a model that answers with the mock's vectors, behind the real embedding service, with what a test
    asks of a provider: every batch is kept, a call can fail with an error the test wrote, and a function can run while
    a call is under way (a delete during ingestion). ``max_batch_texts`` is how much one request of it takes."""

    def __init__(
        self, model: str = "mock-embedding", *, max_batch_texts: int = MockEmbeddingModel.max_batch_texts
    ) -> None:
        self.provider = "mock"
        self.model = model
        self.max_batch_texts = max_batch_texts
        self.max_batch_characters = MockEmbeddingModel.max_batch_characters
        self._mock = MockEmbeddingModel()
        self.dimensions = self._mock.dimensions
        self.batches: list[tuple[str, list[str]]] = []  # (purpose, texts)
        self.failures: dict[int, Exception] = {}  # by the number of the call for documents, from 1
        self.during: Callable[[int], None] | None = None  # runs during a call for documents, with its number
        self.during_query: Callable[[], None] | None = None
        self._calls_for_documents = 0

    def embed(self, texts: Sequence[str], purpose: EmbeddingPurpose) -> Embeddings:
        self.batches.append((str(purpose), list(texts)))
        if str(purpose) == str(EmbeddingPurpose.QUERY):
            if self.during_query is not None:
                self.during_query()
        else:
            self._calls_for_documents += 1
            if self.during is not None:
                self.during(self._calls_for_documents)
            if (error := self.failures.pop(self._calls_for_documents, None)) is not None:
                raise error
        return self._mock.embed(texts, purpose)

    def embedded_passages(self) -> list[str]:
        """Every text of a document this model was asked to embed, in order, a failed call's included."""
        return [text for purpose, texts in self.batches if purpose != str(EmbeddingPurpose.QUERY) for text in texts]


def base(org: str | None = None) -> str:
    return "/api/v1/rag" if org is None else f"/api/v1/orgs/{org}/rag"


def add_text(
    harness: Harness, user: str, title: str, text: str, *, org: str | None = None, headers: dict[str, str] | None = None
) -> Any:
    return harness.client.post(
        f"{base(org)}/documents",
        json={"title": title, "text": text},
        headers={**harness.login(user), **(headers or {})},
    )


def added(response: Any) -> str:
    assert response.status_code == 201, response.text
    return response.json()["document"]["id"]


def document(harness: Harness, user: str, document_id: str, *, org: str | None = None) -> dict[str, Any]:
    r = harness.client.get(f"{base(org)}/documents/{document_id}", headers=harness.login(user))
    assert r.status_code == 200, r.text
    return r.json()


def search(harness: Harness, user: str, query: str, *, org: str | None = None, limit: int | None = None) -> Any:
    body: dict[str, Any] = {"query": query} if limit is None else {"query": query, "limit": limit}
    return harness.client.post(f"{base(org)}/search", json=body, headers=harness.login(user))


def found(harness: Harness, user: str, query: str, *, org: str | None = None) -> list[str]:
    r = search(harness, user, query, org=org)
    assert r.status_code == 200, r.text
    return [passage["text"] for passage in r.json()["passages"]]


def ask(harness: Harness, user: str, question: str, *, org: str | None = None) -> Any:
    return harness.client.post(f"{base(org)}/answer", json={"question": question}, headers=harness.login(user))


def drain(harness: Harness) -> None:
    """Let the outbox's retries come due, and run them and what they record."""
    harness.clock.advance(hours=2)
    harness.container.kernel.outbox.drain()


def passages(harness: Harness, document_id: str) -> list[tuple[int, str, bool]]:
    """Every stored passage of a document: (position, text, has a vector)."""
    return superuser_query(
        harness.database_url,
        "SELECT position, text, embedding IS NOT NULL FROM app.rag_chunks WHERE document_id = %s ORDER BY position",
        (document_id,),
    )


def upload(
    harness: Harness,
    user: str,
    name: str,
    content: bytes,
    *,
    media_type: str = "text/plain",
    org: str | None = None,
    complete: bool = True,
) -> str:
    """Upload a file to the local store as the browser does, and complete it: its text is then read."""
    files = "/api/v1/files" if org is None else f"/api/v1/orgs/{org}/files"
    headers = harness.login(user)
    body = {"name": name, "media_type": media_type, "size_bytes": len(content)}
    created = harness.client.post(files, json=body, headers=headers)
    assert created.status_code == 201, created.text
    address = urlsplit(created.json()["upload"]["url"])
    put = harness.client.put(
        f"{address.path}?{address.query}", content=content, headers=created.json()["upload"]["headers"]
    )
    assert put.status_code == 200, put.text
    file_id = created.json()["file"]["id"]
    if complete:
        done = harness.client.post(f"{files}/{file_id}/complete", headers=headers)
        assert done.status_code == 200, done.text
    return file_id


def add_file(harness: Harness, user: str, file_id: str, *, org: str | None = None) -> Any:
    return harness.client.post(f"{base(org)}/documents", json={"file_id": file_id}, headers=harness.login(user))
