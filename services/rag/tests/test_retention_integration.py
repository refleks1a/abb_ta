"""Old snapshots make room for new ones; what an answer cited stays."""

import asyncio
import os
from collections.abc import Iterator
from typing import Any
from uuid import UUID, uuid4

import pytest
from alembic import command
from fastapi.testclient import TestClient
from rag_test_support import delete_test_snapshots, export_payload, upload, wait_ready
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from abb_rag.config import Settings
from abb_rag.db import create_sessionmaker
from abb_rag.embeddings import HashEmbedder
from abb_rag.main import create_app
from abb_rag.migrate import alembic_config
from abb_rag.retention import mark_cited

DATABASE_URL = os.environ.get("RAG_TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not DATABASE_URL, reason="RAG_TEST_DATABASE_URL is not set"),
]


@pytest.fixture
def client(request: pytest.FixtureRequest) -> Iterator[TestClient]:
    assert DATABASE_URL
    command.upgrade(alembic_config(DATABASE_URL), "head")
    asyncio.run(delete_test_snapshots(DATABASE_URL))
    settings = Settings(database_url=DATABASE_URL, keep_snapshots=getattr(request, "param", 2))
    with TestClient(create_app(settings, embedder=HashEmbedder(1536))) as test_client:
        yield test_client
    asyncio.run(delete_test_snapshots(DATABASE_URL))


def _index(client: TestClient) -> str:
    _, created = upload(client, export_payload(uuid4().hex))
    assert wait_ready(client, created["dataset_id"])["status"] == "ready"
    dataset_id: str = created["dataset_id"]
    return dataset_id


def _search(client: TestClient, dataset_id: str) -> Any:
    return client.post("/v1/search", json={"query": "Komissiya", "dataset_id": dataset_id})


def _status(client: TestClient, dataset_id: str) -> str:
    status: str = client.get(f"/v1/snapshots/{dataset_id}").json()["status"]
    return status


async def _cite(passage_id: str) -> None:
    engine = create_async_engine(DATABASE_URL or "")
    await mark_cited(create_sessionmaker(engine), [UUID(passage_id)])
    await engine.dispose()


async def _left(dataset_id: str) -> dict[str, int]:
    engine = create_async_engine(DATABASE_URL or "")
    counts = {}
    async with engine.connect() as connection:
        for table in ("passages", "pages", "service_points", "exports"):
            query = text(f"SELECT count(*) FROM rag.{table} WHERE dataset_id = :id")
            counts[table] = await connection.scalar(query, {"id": dataset_id}) or 0
    await engine.dispose()
    return counts


def test_the_oldest_makes_room_and_keeps_what_was_cited(client: TestClient) -> None:
    oldest = _index(client)
    hits = _search(client, oldest).json()["hits"]
    cited, uncited = hits[0]["passage_id"], hits[1]["passage_id"]
    saved = client.get(f"/v1/passages/{cited}").json()
    asyncio.run(_cite(cited))
    second = _index(client)
    assert _status(client, oldest) == "ready"  # two are kept

    newest = _index(client)
    _settle(client)
    assert [_status(client, one) for one in (oldest, second, newest)] == [
        "retired",
        "ready",
        "ready",
    ]
    # The citation opens as before; the rest is gone, and nothing more can be asked.
    assert client.get(f"/v1/passages/{cited}").json() == saved
    assert client.get(f"/v1/passages/{uncited}").status_code == 404
    left = asyncio.run(_left(oldest))
    assert (left["passages"], left["pages"], left["exports"]) == (1, 1, 0)
    refused = _search(client, oldest)
    assert refused.status_code == 409
    assert "start a new conversation" in refused.json()["detail"]
    assert _search(client, second).status_code == 200
    assert client.get("/v1/snapshots").json()["default_dataset_id"] == newest


@pytest.mark.parametrize("client", [None], indirect=True)
def test_everything_is_kept_unless_a_number_is_set(client: TestClient) -> None:
    snapshots = [_index(client) for _ in range(4)]
    _settle(client)
    assert {_status(client, one) for one in snapshots} == {"ready"}


@pytest.mark.parametrize("client", [1], indirect=True)
def test_a_retired_file_can_be_indexed_again(client: TestClient) -> None:
    payload = export_payload(uuid4().hex)
    _, first = upload(client, payload)
    wait_ready(client, first["dataset_id"])
    _index(client)
    _settle(client)
    assert _status(client, first["dataset_id"]) == "retired"
    code, again = upload(client, payload)
    assert (code, again["dataset_id"] == first["dataset_id"]) == (202, False)
    assert wait_ready(client, again["dataset_id"])["status"] == "ready"


def _settle(client: TestClient) -> None:
    """Retiring follows publishing; wait for it."""
    assert client.portal
    client.portal.call(client.app.state.indexer.wait)  # type: ignore[attr-defined, call-arg]
