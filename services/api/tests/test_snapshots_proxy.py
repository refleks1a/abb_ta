"""The API forwards snapshot requests to the RAG service and validates the JSON contract."""

from collections.abc import Callable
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
                "embedding_model": "text-embedding-3-small",
                "embedding_dimensions": 1536,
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
