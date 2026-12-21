"""Upload → index → publish → search, against the Compose PostgreSQL and an offline embedder.

Run with the database up (`docker compose up -d --wait db`) and RAG_TEST_DATABASE_URL set.
"""

import asyncio
import gzip
import os
import time
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import create_async_engine

from abb_contracts.export import (
    CrawlSummary,
    DatasetExport,
    Extraction,
    FaqBlock,
    HeadingBlock,
    Page,
    ServicePoint,
    ServicePointKind,
    Term,
    TermsBlock,
)
from abb_rag import ingestion
from abb_rag.config import Settings
from abb_rag.embeddings import EmbeddingError, HashEmbedder
from abb_rag.main import create_app
from abb_rag.migrate import alembic_config
from abb_rag.models import Dataset

DATABASE_URL = os.environ.get("RAG_TEST_DATABASE_URL")
NOW = datetime(2026, 12, 20, tzinfo=UTC)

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
    asyncio.run(_delete_test_snapshots(DATABASE_URL))


async def _delete_test_snapshots(database_url: str) -> None:
    """Snapshots built here are published; left behind, they would become the default."""
    engine = create_async_engine(database_url)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                delete(Dataset).where(Dataset.embedding_model == HashEmbedder.model)
            )
    finally:
        await engine.dispose()


def _export(nonce: str, fee: str = "Kredit üzrə - 2,5% (min. 2 AZN)") -> bytes:
    card = Page(
        url="https://abb-bank.az/ferdi/kartlar/tamkart",
        canonical_url="https://abb-bank.az/ferdi/kartlar/tamkart",
        title=f"TamKart Classic {nonce}",
        language="az",
        collected_at=NOW,
        content_hash="sha256:1",
        extraction=Extraction.CMS,
        blocks=[
            HeadingBlock(level=2, text="Tariflər"),
            TermsBlock(caption="Tariflər", items=[Term(label="Komissiya", value=fee)]),
            HeadingBlock(level=2, text="FAQ"),
            FaqBlock(question="Kartı necə sifariş edim?", answer="ABB mobile tətbiqi ilə."),
        ],
    )
    atm = ServicePoint(
        id="atm:1",
        kind=ServicePointKind.ATM,
        language="az",
        name="ATM Gənclik Mall",
        address="Fətəli Xan Xoyski 14",
        latitude=40.4,
        longitude=49.85,
        features=["Cash-in"],
        source_url="https://abb-bank.az/atm",
    )
    export = DatasetExport(
        source="https://abb-bank.az",
        scraper_version="test",
        generated_at=NOW,
        pages=[card],
        service_points=[atm],
        crawl=CrawlSummary.of(NOW, NOW, [], []),
    )
    return export.model_dump_json().encode()


def _upload(client: TestClient, payload: bytes) -> tuple[int, dict[str, Any]]:
    response = client.post(
        "/v1/snapshots",
        content=gzip.compress(payload),
        headers={"Content-Type": "application/json", "Content-Encoding": "gzip"},
    )
    return response.status_code, response.json()


def _wait_ready(client: TestClient, dataset_id: str) -> dict[str, Any]:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        body: dict[str, Any] = client.get(f"/v1/snapshots/{dataset_id}").json()
        if body["status"] != "indexing":
            return body
        time.sleep(0.05)
    raise AssertionError("indexing did not finish")


def test_upload_indexes_publishes_and_searches(client: TestClient) -> None:
    status, created = _upload(client, _export(uuid4().hex))
    assert status == 202, created
    assert created["status"] == "indexing"

    ready = _wait_ready(client, created["dataset_id"])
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
    _, first = _upload(client, _export(nonce))
    _wait_ready(client, first["dataset_id"])

    status, again = _upload(client, _export(nonce))
    assert (status, again["dataset_id"]) == (200, first["dataset_id"])

    embedder.embedded.clear()
    _, changed = _upload(client, _export(nonce, fee="Kredit üzrə - 3% (min. 2 AZN)"))
    assert changed["dataset_id"] != first["dataset_id"]
    assert _wait_ready(client, changed["dataset_id"])["status"] == "ready"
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
    payload = _export(uuid4().hex)
    embedder.calls, embedder.fail_after = 0, 1
    embedder.embedded.clear()
    _, first = _upload(client, payload)
    failed = _wait_ready(client, first["dataset_id"])
    assert failed["status"] == "failed"
    assert failed["error"] == "Indexing failed: OpenAI embeddings failed: RateLimitError"
    kept = failed["embedded_count"]
    assert 1 <= kept < failed["passage_count"]  # vectors stored before the failure

    embedder.fail_after = None
    embedder.embedded.clear()
    _, retry = _upload(client, payload)  # a failed snapshot is not reused; a new one is built
    assert retry["dataset_id"] != first["dataset_id"]
    assert _wait_ready(client, retry["dataset_id"])["status"] == "ready"
    # Only what the failed run did not store is embedded again.
    assert len(embedder.embedded) == failed["passage_count"] - kept
