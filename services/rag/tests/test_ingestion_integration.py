"""Upload → index → publish → search, against the Compose PostgreSQL and an offline embedder.

Run with the database up (`docker compose up -d --wait db`) and RAG_TEST_DATABASE_URL set.
"""

import asyncio
import os
import time
from collections.abc import Iterator, Sequence
from uuid import uuid4

import pytest
from alembic import command
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from rag_test_support import delete_test_snapshots, export_payload, upload, wait_ready

from abb_rag import ingestion, telemetry
from abb_rag.config import Settings
from abb_rag.embeddings import EmbeddingError, HashEmbedder
from abb_rag.main import create_app
from abb_rag.migrate import alembic_config

DATABASE_URL = os.environ.get("RAG_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not DATABASE_URL, reason="RAG_TEST_DATABASE_URL is not set"),
]


class CountingEmbedder(HashEmbedder):
    """Records what it embeds; fails every call after `fail_after` calls when set."""

    def __init__(self) -> None:
        super().__init__(1536)
        self.embedded: list[str] = []
        self.calls = 0
        self.fail_after: int | None = None

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        self.calls += 1
        if self.fail_after is not None and self.calls > self.fail_after:
            raise EmbeddingError("OpenAI embeddings failed: RateLimitError")
        self.embedded.extend(texts)
        return await super().embed(texts)


@pytest.fixture(scope="module")
def embedder() -> CountingEmbedder:
    return CountingEmbedder()


@pytest.fixture(scope="module")
def client(embedder: CountingEmbedder) -> Iterator[TestClient]:
    assert DATABASE_URL
    command.upgrade(alembic_config(DATABASE_URL), "head")
    app = create_app(Settings(database_url=DATABASE_URL), embedder=embedder)
    with TestClient(app) as test_client:
        yield test_client
    asyncio.run(delete_test_snapshots(DATABASE_URL))


def test_upload_indexes_publishes_and_searches(client: TestClient) -> None:
    status, created = upload(client, export_payload(uuid4().hex))
    assert status == 202, created
    assert created["status"] == "indexing"

    ready = wait_ready(client, created["dataset_id"])
    assert ready["status"] == "ready", ready
    assert ready["published_at"] is not None
    # Terms, FAQ, and the ATM; the ATM list page was not exported, so it gets a stub page.
    assert (ready["passage_count"], ready["embedded_count"], ready["page_count"]) == (3, 3, 2)

    found = client.post(
        "/v1/search",
        json={"query": "TamKart komissiya kredit", "dataset_id": created["dataset_id"]},
    ).json()
    top = found["hits"][0]
    assert top["passage_type"] == "table"
    assert top["heading_path"] == ["Tariflər"]
    assert "2,5% (min. 2 AZN)" in top["text"]
    assert top["page_url"] == "https://abb-bank.az/ferdi/kartlar/tamkart"

    atm = client.post(
        "/v1/search", json={"query": "Gənclik Mall bankomat", "dataset_id": ready["dataset_id"]}
    ).json()["hits"][0]
    assert atm["passage_type"] == "service_point"
    assert atm["text"].startswith("Bankomat: ATM Gənclik Mall")
    assert (atm["page_title"], atm["page_url"]) == ("Bankomatlar", "https://abb-bank.az/atm")


def test_the_same_file_reuses_its_snapshot_and_unchanged_passages_reuse_vectors(
    client: TestClient, embedder: CountingEmbedder
) -> None:
    nonce = uuid4().hex
    _, first = upload(client, export_payload(nonce))
    wait_ready(client, first["dataset_id"])

    status, again = upload(client, export_payload(nonce))
    assert (status, again["dataset_id"]) == (200, first["dataset_id"])

    embedder.embedded.clear()
    _, changed = upload(client, export_payload(nonce, fee="Kredit üzrə - 3% (min. 2 AZN)"))
    assert changed["dataset_id"] != first["dataset_id"]
    assert wait_ready(client, changed["dataset_id"])["status"] == "ready"
    assert len(embedder.embedded) == 1  # only the changed fee row
    assert "3% (min. 2 AZN)" in embedder.embedded[0]


def test_bad_uploads_are_refused_with_a_reason(client: TestClient) -> None:
    response = client.post("/v1/snapshots", content=b'{"pages": []}')
    assert response.status_code == 422
    assert "Not an ABB dataset export" in response.json()["detail"]

    response = client.post(
        "/v1/snapshots", content=b"not gzip", headers={"Content-Encoding": "gzip"}
    )
    assert response.status_code == 400


def test_a_failed_run_keeps_its_vectors_and_the_retry_reuses_them(
    client: TestClient, embedder: CountingEmbedder, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ingestion, "PROGRESS_STEP", 1)  # one input per embedding call
    payload = export_payload(uuid4().hex)
    embedder.calls, embedder.fail_after = 0, 1
    embedder.embedded.clear()
    _, first = upload(client, payload)
    failed = wait_ready(client, first["dataset_id"])
    assert failed["status"] == "failed"
    assert failed["error"] == "Indexing failed: OpenAI embeddings failed: RateLimitError"
    kept = failed["embedded_count"]
    assert 1 <= kept < failed["passage_count"]  # vectors stored before the failure

    embedder.fail_after = None
    embedder.embedded.clear()
    _, retry = upload(client, payload)  # a failed snapshot is not reused; a new one is built
    assert retry["dataset_id"] != first["dataset_id"]
    assert wait_ready(client, retry["dataset_id"])["status"] == "ready"
    # Only what the failed run did not store is embedded again.
    assert len(embedder.embedded) == failed["passage_count"] - kept


def test_reuse_only_accepts_an_indexed_file_and_refuses_any_other(client: TestClient) -> None:
    """What a visitor who is no operator may upload: nothing that costs embeddings."""
    known, new = export_payload(uuid4().hex), export_payload(uuid4().hex)
    _, created = upload(client, known)
    wait_ready(client, created["dataset_id"])
    before = len(client.get("/v1/snapshots").json()["snapshots"])

    same = client.post("/v1/snapshots?reuse_only=true", content=known)
    assert (same.status_code, same.json()["dataset_id"]) == (200, created["dataset_id"])
    refused = client.post("/v1/snapshots?reuse_only=true", content=new)
    assert refused.status_code == 403
    assert "only an operator" in refused.json()["detail"]
    assert len(client.get("/v1/snapshots").json()["snapshots"]) == before


def test_a_trace_shows_how_a_snapshot_was_indexed(client: TestClient) -> None:
    exporter = InMemorySpanExporter()
    telemetry.provider().add_span_processor(SimpleSpanProcessor(exporter))
    _, created = upload(client, export_payload(uuid4().hex))
    wait_ready(client, created["dataset_id"])

    # The snapshot is ready just before its last step is closed.
    deadline = time.monotonic() + 5
    while "indexing" not in [span.name for span in exporter.get_finished_spans()]:
        assert time.monotonic() < deadline
        time.sleep(0.01)

    spans = sorted(exporter.get_finished_spans(), key=lambda span: span.start_time or 0)
    [indexing] = [span for span in spans if span.name == "indexing"]
    assert (indexing.attributes or {})["snapshot"] == created["dataset_id"]
    assert indexing.context
    steps = [
        span.name
        for span in spans
        if span.parent and span.parent.span_id == indexing.context.span_id
    ]
    assert steps == ["indexing.store", "indexing.reuse", "indexing.embed"]
