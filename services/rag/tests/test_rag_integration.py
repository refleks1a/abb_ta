"""RAG service against the Compose PostgreSQL: migrations, readiness, and snapshot listing.

Run with the database up (`docker compose up -d --wait db`) and RAG_TEST_DATABASE_URL set
(see .env.example). It points at the separate `abb_test` database, never the dev data.
"""

import asyncio
import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from abb_rag.config import Settings
from abb_rag.main import create_app
from abb_rag.migrate import alembic_config
from abb_rag.models import Dataset

DATABASE_URL = os.environ.get("RAG_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not DATABASE_URL, reason="RAG_TEST_DATABASE_URL is not set"),
]


@pytest.fixture(scope="module")
def database_url() -> str:
    """The test database, migrated to the head revision."""
    assert DATABASE_URL
    command.upgrade(alembic_config(DATABASE_URL), "head")
    return DATABASE_URL


@pytest.fixture(scope="module")
def client(database_url: str) -> Iterator[TestClient]:
    with TestClient(create_app(Settings(database_url=database_url))) as test_client:
        yield test_client


async def _insert(database_url: str, datasets: list[Dataset]) -> None:
    engine = create_async_engine(database_url)
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session, session.begin():
            session.add_all(datasets)
    finally:
        await engine.dispose()


async def _delete(database_url: str, ids: list[UUID]) -> None:
    engine = create_async_engine(database_url)
    try:
        async with engine.begin() as connection:
            await connection.execute(delete(Dataset).where(Dataset.id.in_(ids)))
    finally:
        await engine.dispose()


def _dataset(status: str, created_at: datetime, published_at: datetime | None) -> Dataset:
    return Dataset(
        id=uuid4(),
        status=status,
        source="upload",
        checksum=f"sha256:{uuid4().hex}",
        collected_at=created_at,
        created_at=created_at,
        published_at=published_at,
        page_count=0,
        passage_count=0,
        parser_version="test",
        chunker_version="test",
        embedding_model="text-embedding-3-small",
        embedding_dimensions=1536,
        error=None,
    )


def test_readiness_reports_database_pgvector_and_migrations(client: TestClient) -> None:
    response = client.get("/readyz")
    body = response.json()

    assert response.status_code == 200, body
    assert body["ready"] is True
    assert {check["name"]: check["status"] for check in body["checks"]} == {
        "database": "ok",
        "pgvector": "ok",
        "migrations": "ok",
    }


def test_default_snapshot_is_the_latest_published_ready_one(
    client: TestClient, database_url: str
) -> None:
    now = datetime.now(UTC)
    older_ready = _dataset("ready", now - timedelta(days=3), now - timedelta(days=3))
    newer_ready = _dataset("ready", now - timedelta(days=1), now - timedelta(days=1))
    newest_failed = _dataset("failed", now, None)
    datasets = [older_ready, newer_ready, newest_failed]
    asyncio.run(_insert(database_url, datasets))
    try:
        body = client.get("/v1/snapshots").json()
    finally:
        asyncio.run(_delete(database_url, [d.id for d in datasets]))

    listed = [UUID(s["dataset_id"]) for s in body["snapshots"]]
    ours = [d.id for d in datasets]
    assert [i for i in listed if i in ours] == [newest_failed.id, newer_ready.id, older_ready.id]
    assert UUID(body["default_dataset_id"]) == newer_ready.id


async def test_ready_requires_published_at(database_url: str) -> None:
    """A snapshot cannot be marked ready without being published (database constraint)."""
    with pytest.raises(IntegrityError, match="ck_datasets_ready_is_published"):
        await _insert(database_url, [_dataset("ready", datetime.now(UTC), None)])
