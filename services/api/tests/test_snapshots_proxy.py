"""The API forwards snapshot requests to the RAG service and validates the JSON contract."""

import gzip
import json
from collections.abc import Callable
from typing import Any
from uuid import uuid4

import httpx
import pytest

from abb_api.config import Settings
from abb_api.main import create_app
from abb_api.rag_client import RagClient, RagUnavailableError, get_rag_client

Handler = Callable[[httpx.Request], httpx.Response]


def rag_client(handler: Handler) -> RagClient:
    transport = httpx.MockTransport(handler)
    return RagClient(httpx.AsyncClient(transport=transport, base_url="http://rag"))


@pytest.fixture
def make_api() -> Callable[[Handler], httpx.AsyncClient]:
    def build(handler: Handler) -> httpx.AsyncClient:
        app = create_app(Settings(database_url="postgresql+asyncpg://unused/unused"))
        app.dependency_overrides[get_rag_client] = lambda: rag_client(handler)
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://api")

    return build


@pytest.fixture
def snapshot_payload() -> dict[str, object]:
    dataset_id = str(uuid4())
    return {
        "snapshots": [
            {
                "dataset_id": dataset_id,
                "status": "ready",
                "source": "upload",
                "checksum": "sha256:abc",
                "collected_at": "2026-12-20T10:00:00Z",
                "created_at": "2026-12-20T10:05:00Z",
                "published_at": "2026-12-20T10:06:00Z",
                "page_count": 12,
                "passage_count": 140,
                "embedded_count": 140,
                "embedding_model": "text-embedding-3-small",
                "embedding_dimensions": 1536,
                "error": None,
                "export_bytes": 20_000_000,
            }
        ],
        "default_dataset_id": dataset_id,
    }


async def test_snapshots_are_forwarded_from_rag(
    make_api: Callable[[Handler], httpx.AsyncClient], snapshot_payload: dict[str, object]
) -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(200, json=snapshot_payload)

    async with make_api(handler) as api:
        response = await api.get("/api/snapshots")

    assert response.status_code == 200
    assert response.json() == snapshot_payload
    assert seen == ["/v1/snapshots"]


async def test_rag_outage_becomes_bad_gateway(
    make_api: Callable[[Handler], httpx.AsyncClient],
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    async with make_api(handler) as api:
        response = await api.get("/api/snapshots")

    assert response.status_code == 502


async def test_contract_violation_from_rag_is_rejected() -> None:
    client = rag_client(lambda request: httpx.Response(200, json={"snapshots": "not a list"}))
    with pytest.raises(RagUnavailableError, match="violates contract"):
        await client.list_snapshots()


async def test_readiness_keeps_the_report_when_rag_answers_503() -> None:
    report = {
        "service": "rag",
        "version": "0.1.0",
        "ready": False,
        "checks": [{"name": "database", "status": "fail", "latency_ms": 3.0, "detail": "down"}],
    }
    client = rag_client(lambda request: httpx.Response(503, json=report))
    parsed = await client.readiness()
    assert not parsed.ready
    assert parsed.checks[0].detail == "down"


async def test_upload_is_forwarded_as_gzip_and_keeps_rag_status(
    make_api: Callable[[Handler], httpx.AsyncClient], snapshot_payload: dict[str, Any]
) -> None:
    snapshot = {**snapshot_payload["snapshots"][0], "status": "indexing", "published_at": None}
    received: list[tuple[bytes, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        received.append((request.content, request.headers.get("content-encoding")))
        return httpx.Response(202, json=snapshot)

    payload = gzip.compress(b'{"pages": []}')
    async with make_api(handler) as api:
        response = await api.post(
            "/api/snapshots", content=payload, headers={"Content-Encoding": "gzip"}
        )

    assert response.status_code == 202
    assert response.json()["status"] == "indexing"
    assert received == [(payload, "gzip")]  # forwarded byte for byte


async def test_upload_refusal_keeps_the_rag_reason(
    make_api: Callable[[Handler], httpx.AsyncClient],
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(422, json={"detail": "Not an ABB dataset export: pages: missing"})

    async with make_api(handler) as api:
        response = await api.post("/api/snapshots", content=b"{}")

    assert response.status_code == 422
    assert response.json()["detail"] == "Not an ABB dataset export: pages: missing"


async def test_a_stated_reason_for_503_reaches_the_browser(
    make_api: Callable[[Handler], httpx.AsyncClient],
) -> None:
    reason = "Indexing is unavailable: OPENAI_API_KEY is not set for the RAG service."

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"detail": reason})

    async with make_api(handler) as api:
        response = await api.post("/api/snapshots", content=b"{}")

    assert response.status_code == 503
    assert response.json()["detail"] == reason


async def test_search_is_forwarded_and_validated(
    make_api: Callable[[Handler], httpx.AsyncClient],
) -> None:
    dataset_id = str(uuid4())
    hit = {
        "passage_id": str(uuid4()),
        "score": 0.81,
        "passage_type": "table",
        "heading_path": ["Tariflər"],
        "text": "Komissiya: Kredit üzrə - 2,5%",
        "page_url": "https://abb-bank.az/ferdi/kartlar/tamkart",
        "page_title": "TamKart Classic",
        "language": "az",
        "collected_at": "2026-12-20T10:00:00Z",
    }
    sent: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        body = {
            "dataset_id": dataset_id,
            "query": "komissiya",
            "mode": "hybrid",
            "embedding_model": "m",
            "hits": [hit],
        }
        return httpx.Response(200, json=body)

    async with make_api(handler) as api:
        response = await api.post("/api/search", json={"query": "komissiya", "limit": 5})

    assert response.status_code == 200
    assert response.json()["hits"][0]["text"] == hit["text"]
    assert sent == [{"query": "komissiya", "dataset_id": None, "limit": 5, "mode": "hybrid"}]
