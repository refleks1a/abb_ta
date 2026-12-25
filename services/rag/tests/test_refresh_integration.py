"""Refresh from ABB: one at a time, noticed when its worker dies, and never at the expense of
the data in use."""

import asyncio
import gzip
import json
import os
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from uuid import uuid4

import httpx
import pytest
from alembic import command
from fastapi.testclient import TestClient
from prometheus_client import REGISTRY
from rag_test_support import delete_test_snapshots, export_payload, upload, wait_ready
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from abb_rag import refresh
from abb_rag.config import Settings
from abb_rag.embeddings import EmbeddingError, HashEmbedder
from abb_rag.main import create_app
from abb_rag.migrate import alembic_config
from abb_rag.routes import refresh as refresh_routes

DATABASE_URL = os.environ.get("RAG_TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not DATABASE_URL, reason="RAG_TEST_DATABASE_URL is not set"),
]


def _sql(statement: str, **values: Any) -> None:
    async def execute() -> None:
        assert DATABASE_URL
        engine = create_async_engine(DATABASE_URL)
        async with engine.begin() as connection:
            await connection.execute(text(statement), values)
        await engine.dispose()

    asyncio.run(execute())


class FailingEmbedder(HashEmbedder):
    """Fails while `broken`, as OpenAI does without credit."""

    broken = False

    async def embed(self, texts: Any) -> list[list[float]]:
        if self.broken:
            raise EmbeddingError("OpenAI quota exhausted")
        return await super().embed(texts)


@pytest.fixture(scope="module")
def embedder() -> FailingEmbedder:
    return FailingEmbedder(1536)


@pytest.fixture(scope="module")
def client(embedder: FailingEmbedder) -> Iterator[TestClient]:
    assert DATABASE_URL
    command.upgrade(alembic_config(DATABASE_URL), "head")
    app = create_app(Settings(database_url=DATABASE_URL), embedder=embedder)
    with TestClient(app) as test_client:
        yield test_client
    asyncio.run(delete_test_snapshots(DATABASE_URL))
    _sql("DELETE FROM rag.refresh_jobs")


@pytest.fixture(autouse=True)
def _no_jobs(client: TestClient, embedder: FailingEmbedder) -> None:
    embedder.broken = False
    _sql("DELETE FROM rag.refresh_jobs")


def _start(client: TestClient) -> dict[str, Any]:
    response = client.post("/v1/refresh")
    assert response.status_code == 202, response.text
    body: dict[str, Any] = response.json()
    return body


def _claim(client: TestClient) -> dict[str, Any] | None:
    job: dict[str, Any] | None = client.post("/v1/refresh/claim").json()["job"]
    return job


def _status(client: TestClient) -> dict[str, Any]:
    job: dict[str, Any] = client.get("/v1/refresh").json()["job"]
    return job


def _hand_over(client: TestClient, job_id: str, payload: bytes) -> int:
    headers = {"Content-Type": "application/json", "Content-Encoding": "gzip"}
    path = f"/v1/refresh/{job_id}/export"
    return client.post(path, content=gzip.compress(payload), headers=headers).status_code


def _with_pages(payload: bytes, count: int) -> bytes:
    export = json.loads(payload)
    [page] = export["pages"]
    export["pages"] = [
        {**page, "url": f"{page['url']}-{n}", "canonical_url": f"{page['url']}-{n}"}
        for n in range(count)
    ]
    return json.dumps(export).encode()


def test_a_refresh_becomes_the_default_and_can_be_taken_over(client: TestClient) -> None:
    assert client.get("/v1/refresh").json() == {"job": None}
    payload = export_payload(uuid4().hex)
    started = _start(client)
    assert (started["stage"], started["total"]) == ("queued", 0)

    claimed = _claim(client)
    assert claimed is not None
    assert (claimed["job_id"], claimed["stage"]) == (started["job_id"], "crawling")
    assert _claim(client) is None  # a second worker gets nothing

    body = {"step": "pages", "done": 120, "total": 3745}
    client.post(f"/v1/refresh/{started['job_id']}/progress", json=body)
    seen = _status(client)
    assert (seen["step"], seen["done"], seen["total"]) == ("pages", 120, 3745)

    assert _hand_over(client, started["job_id"], payload) == 202
    dataset_id = _status(client)["dataset_id"]
    ready = wait_ready(client, dataset_id)
    assert (ready["status"], ready["source"]) == ("ready", "refresh")
    done = _status(client)
    assert (done["stage"], done["error"]) == ("ready", None)
    assert done["finished_at"] is not None
    listed = client.get("/v1/snapshots").json()
    assert listed["default_dataset_id"] == dataset_id
    # Another browser takes the export over, byte for byte, and is recognised at once.
    export = client.get(f"/v1/snapshots/{dataset_id}/export")
    assert export.content == payload
    assert ready["export_bytes"] == len(payload)
    assert upload(client, export.content)[0] == 200


def test_the_end_of_a_refresh_is_counted_once_however_many_are_watching(
    client: TestClient,
) -> None:
    def counted() -> float:
        return REGISTRY.get_sample_value("abb_refreshes_total", {"result": "ready"}) or 0

    before = counted()
    job = _start(client)
    _claim(client)
    assert _hand_over(client, job["job_id"], export_payload(uuid4().hex)) == 202
    wait_ready(client, _dataset_of(job["job_id"]))
    with ThreadPoolExecutor(8) as pool:
        seen = list(pool.map(lambda _: _status(client)["stage"], range(8)))
    assert seen == ["ready"] * 8
    assert counted() == before + 1


def _dataset_of(job_id: str) -> str:
    """Read from the table: asking the service would already note how the refresh ended."""

    async def read() -> str:
        engine = create_async_engine(DATABASE_URL or "")
        async with engine.connect() as connection:
            query = text("SELECT dataset_id FROM rag.refresh_jobs WHERE id = :id")
            found = await connection.scalar(query, {"id": job_id})
        await engine.dispose()
        return str(found)

    return asyncio.run(read())


def test_clicks_at_the_same_moment_share_one_refresh(client: TestClient) -> None:
    with ThreadPoolExecutor(8) as pool:
        replies = list(pool.map(lambda _: client.post("/v1/refresh"), range(8)))
    assert sorted(reply.status_code for reply in replies) == [200] * 7 + [202]
    assert len({reply.json()["job_id"] for reply in replies}) == 1


def _answerable(client: TestClient, dataset_id: str) -> str:
    """A cited passage of the snapshot, as a chat would open it."""
    hits = client.post("/v1/search", json={"query": "Komissiya", "dataset_id": dataset_id}).json()
    passage_id: str = hits["hits"][0]["passage_id"]
    assert client.get(f"/v1/passages/{passage_id}").status_code == 200
    return passage_id


@pytest.mark.parametrize("how", ["reported", "worker died", "never picked up", "indexing failed"])
def test_a_failed_refresh_leaves_the_data_in_use_alone(
    client: TestClient, embedder: FailingEmbedder, how: str
) -> None:
    _, used = upload(client, export_payload(uuid4().hex))
    wait_ready(client, used["dataset_id"])
    passage_id = _answerable(client, used["dataset_id"])

    job_id = _start(client)["job_id"]
    if how == "never picked up":
        _sql("UPDATE rag.refresh_jobs SET created_at = now() - interval '3 minutes'")
        expected = "Is the `refresh` service running?"
    else:
        assert _claim(client) is not None
        if how == "reported":
            body = {"error": "The crawl failed: HTTP 403"}
            assert client.post(f"/v1/refresh/{job_id}/failure", json=body).status_code == 200
            expected = "HTTP 403"
        elif how == "worker died":
            _sql("UPDATE rag.refresh_jobs SET seen_at = now() - interval '3 minutes'")
            expected = "stopped before it finished"
        else:
            embedder.broken = True
            new = export_payload(uuid4().hex, fee=f"Yeni {uuid4().hex}")
            assert _hand_over(client, job_id, new) == 202
            wait_ready(client, _status(client)["dataset_id"])
            embedder.broken = False
            expected = "OpenAI quota exhausted"

    failed = _status(client)
    assert failed["stage"] == "failed"
    assert expected in failed["error"]
    assert client.get("/v1/snapshots").json()["default_dataset_id"] == used["dataset_id"]
    assert client.get(f"/v1/passages/{passage_id}").status_code == 200
    # A worker that was given up on is told to stop, and a new refresh can start.
    late = client.post(f"/v1/refresh/{job_id}/progress", json={"step": "pages"})
    assert late.status_code == 409
    assert _start(client)["job_id"] != job_id


def test_a_crawl_with_far_fewer_pages_is_refused(client: TestClient) -> None:
    _, used = upload(client, _with_pages(export_payload(uuid4().hex), 10))
    wait_ready(client, used["dataset_id"])
    _start(client)
    job = _claim(client)
    assert job is not None
    small = _with_pages(export_payload(uuid4().hex), 5)
    assert _hand_over(client, job["job_id"], small) == 422
    failed = _status(client)
    assert failed["stage"] == "failed"
    assert "only 6 pages, against 11" in failed["error"]  # with the list of ATMs
    assert client.get("/v1/snapshots").json()["default_dataset_id"] == used["dataset_id"]


def test_a_crawl_without_the_atms_is_refused_even_with_every_page(client: TestClient) -> None:
    payload = export_payload(uuid4().hex)
    _, used = upload(client, payload)
    wait_ready(client, used["dataset_id"])
    _start(client)
    job = _claim(client)
    assert job is not None
    export = json.loads(_with_pages(payload, 5))
    export["service_points"] = []
    assert _hand_over(client, job["job_id"], json.dumps(export).encode()) == 422
    assert "only 0 branches and ATMs, against 1" in _status(client)["error"]


def test_a_crawl_without_the_branches_is_refused_even_with_every_atm(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(refresh, "MANY", 2)
    export = json.loads(export_payload(uuid4().hex))
    [atm] = export["service_points"]
    branches = [{**atm, "id": f"branch:{n}", "kind": "branch"} for n in range(2)]
    atms = [{**atm, "id": f"atm:{n}"} for n in range(20)]
    export["service_points"] = [*branches, *atms]
    _, used = upload(client, json.dumps(export).encode())
    wait_ready(client, used["dataset_id"])
    _start(client)
    job = _claim(client)
    assert job is not None
    export["service_points"] = atms
    assert _hand_over(client, job["job_id"], json.dumps(export).encode()) == 422
    assert "only 0 branches, against 2" in _status(client)["error"]


def test_a_broken_export_fails_the_refresh(client: TestClient) -> None:
    _start(client)
    job = _claim(client)
    assert job is not None
    assert _hand_over(client, job["job_id"], b'{"pages": "none"}') == 422
    assert "refused" in _status(client)["error"]


def test_a_snapshot_from_before_exports_were_kept_gets_its_file_back(client: TestClient) -> None:
    payload = export_payload(uuid4().hex)
    _, created = upload(client, payload)
    dataset_id = created["dataset_id"]
    wait_ready(client, dataset_id)
    _sql("DELETE FROM rag.exports WHERE dataset_id = CAST(:id AS uuid)", id=dataset_id)
    assert client.get(f"/v1/snapshots/{dataset_id}/export").status_code == 404
    assert client.get(f"/v1/snapshots/{dataset_id}").json()["export_bytes"] is None
    code, again = upload(client, payload)
    assert (code, again["export_bytes"]) == (200, len(payload))
    assert client.get(f"/v1/snapshots/{dataset_id}/export").content == payload


def test_on_cloud_run_a_refresh_starts_its_job(monkeypatch: pytest.MonkeyPatch) -> None:
    """One job per refresh, and a job that cannot be started fails the refresh at once."""
    assert DATABASE_URL
    name = "projects/p/locations/europe-west1/jobs/abb-refresh"
    started: list[str] = []
    settings = Settings(database_url=DATABASE_URL, refresh_job=name)

    async def run_job(job: str) -> None:
        started.append(job)
        if len(started) > 1:
            raise httpx.ConnectError("no such job")

    monkeypatch.setattr(refresh_routes, "run_job", run_job)
    with TestClient(create_app(settings, embedder=FailingEmbedder(1536))) as cloud:
        first = _start(cloud)
        assert _click(cloud)["job_id"] == first["job_id"]  # a second click
        assert started == [name]
        _claim(cloud)
        cloud.post(f"/v1/refresh/{first['job_id']}/failure", json={"error": "done with it"})
        failed = _click(cloud)
    assert (failed["stage"], failed["error"]) == ("failed", "The refresh job could not be started.")


def _click(client: TestClient) -> dict[str, Any]:
    job: dict[str, Any] = client.post("/v1/refresh").json()
    return job


async def test_a_job_is_started_with_the_services_own_rights() -> None:
    seen: list[httpx.Request] = []

    def google(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"access_token": "ya29.test"})

    await refresh_routes.run_job("projects/p/locations/l/jobs/j", httpx.MockTransport(google))
    call = seen[-1]
    assert str(call.url) == "https://run.googleapis.com/v2/projects/p/locations/l/jobs/j:run"
    assert call.headers["authorization"] == "Bearer ya29.test"


def test_a_database_with_another_clock_does_not_end_a_refresh(client: TestClient) -> None:
    """Docker's clock can fall behind the host's. The time of a click comes from the service."""
    _sql("ALTER TABLE rag.refresh_jobs ALTER created_at SET DEFAULT now() - interval '1 hour'")
    try:
        assert _start(client)["stage"] == "queued"
        assert _status(client)["stage"] == "queued"
    finally:
        _sql("ALTER TABLE rag.refresh_jobs ALTER created_at SET DEFAULT now()")
