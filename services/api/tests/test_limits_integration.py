"""Usage limits: by address, by person and in total, and nothing personal in the table."""

import asyncio
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from uuid import uuid4

import httpx
import pytest
from account_support import OPERATOR, TestKeys, account, accounts_settings
from alembic import command
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from starlette.requests import Request

from abb_api.limits import client_address
from abb_api.main import create_app
from abb_api.migrate import alembic_config
from abb_api.rag_client import RagClient, get_rag_client

DATABASE_URL = os.environ.get("APP_TEST_DATABASE_URL")
needs_database = pytest.mark.skipif(not DATABASE_URL, reason="APP_TEST_DATABASE_URL is not set")
HITS = {
    "dataset_id": str(uuid4()),
    "query": "q",
    "mode": "hybrid",
    "embedding_model": "m",
    "hits": [],
}


@asynccontextmanager
async def _api(**limits: int) -> AsyncIterator[httpx.AsyncClient]:
    assert DATABASE_URL
    await asyncio.to_thread(command.upgrade, alembic_config(DATABASE_URL), "head")
    await _sql("DELETE FROM app.usage")
    settings = accounts_settings(DATABASE_URL).model_copy(update={"trusted_proxies": 1, **limits})
    app = create_app(settings, TestKeys())
    rag = httpx.MockTransport(lambda request: httpx.Response(200, json=HITS))
    app.dependency_overrides[get_rag_client] = lambda: RagClient(
        httpx.AsyncClient(transport=rag, base_url="http://rag")
    )
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://api") as client,
    ):
        yield client


async def _sql(statement: str) -> list[Any]:
    engine = create_async_engine(DATABASE_URL or "")
    async with engine.begin() as connection:
        result = await connection.execute(text(statement))
        rows = list(result) if result.returns_rows else []
    await engine.dispose()
    return rows


async def _search(
    api: httpx.AsyncClient, address: str, who: dict[str, str] | None = None
) -> httpx.Response:
    headers = {"X-Forwarded-For": address, **(who or {"X-Guest-Id": str(uuid4())})}
    return await api.post("/api/search", json={"query": "q"}, headers=headers)


@pytest.mark.integration
@needs_database
async def test_an_address_is_limited_however_many_guests_it_invents() -> None:
    async with _api(questions_per_hour_address=3) as api:
        codes = [(await _search(api, "203.0.113.7")).status_code for _ in range(4)]
        assert codes == [200, 200, 200, 429]
        # Writing an address of one's own in front does not help.
        assert (await _search(api, "198.51.100.1, 203.0.113.7")).status_code == 429
        refused = await _search(api, "203.0.113.7")
        assert refused.json()["detail"] == (
            "Too many questions from your network for now. Please try again in an hour."
        )
        assert 0 < int(refused.headers["retry-after"]) <= 3601
        assert (await _search(api, "203.0.113.8")).status_code == 200


@pytest.mark.integration
@needs_database
async def test_a_person_and_the_total_are_limited() -> None:
    async with _api(questions_per_day_person=2, questions_per_day_total=4) as api:
        one = {"X-Guest-Id": str(uuid4())}
        assert [(await _search(api, f"203.0.113.{n}", one)).status_code for n in range(3)] == [
            200,
            200,
            429,
        ]
        # The refused one did not count towards the total: two are left.
        codes = [(await _search(api, "203.0.113.9")).status_code for _ in range(3)]
        assert codes == [200, 200, 429]
        # An operator can still work, and is counted.
        operator = account(OPERATOR)
        assert (await _search(api, "203.0.113.9", operator)).status_code == 200


@pytest.mark.integration
@needs_database
async def test_many_at_once_never_pass_the_limit() -> None:
    async with _api(questions_per_day_total=7) as api:
        replies = await asyncio.gather(*(_search(api, f"203.0.113.{n}") for n in range(30)))
        assert sorted(reply.status_code for reply in replies) == [200] * 7 + [429] * 23


@pytest.mark.integration
@needs_database
async def test_no_address_is_stored_and_old_counts_go() -> None:
    async with _api(questions_per_hour_address=9, questions_per_day_person=9) as api:
        await _search(api, "203.0.113.7")
    stored = " ".join(str(tuple(row)) for row in await _sql("SELECT * FROM app.usage"))
    assert "question:address:" in stored
    assert "203.0.113" not in stored
    await _sql("UPDATE app.usage SET window_start = window_start - interval '3 days'")
    async with _api() as api:  # starting up tidies, as does every sweep
        await asyncio.sleep(0.3)
        assert (await _search(api, "203.0.113.7")).status_code == 200
    assert await _sql("SELECT * FROM app.usage") == []


@pytest.mark.parametrize(
    ("forwarded", "proxies", "address"),
    [
        (None, 0, "10.0.0.1"),
        ("203.0.113.7", 0, "10.0.0.1"),  # no proxy is trusted, so the header proves nothing
        ("203.0.113.7", 1, "203.0.113.7"),
        ("6.6.6.6, 203.0.113.7", 1, "203.0.113.7"),
        ("6.6.6.6, 203.0.113.7, 35.1.1.1", 2, "203.0.113.7"),
        (None, 1, "10.0.0.1"),
        ("2001:db8:1:2:3:4:5:6", 1, "2001:db8:1:2::/64"),
        ("::ffff:203.0.113.7", 1, "203.0.113.7"),
        ("nonsense", 1, "unknown"),
    ],
)
def test_client_address(forwarded: str | None, proxies: int, address: str) -> None:
    headers = [(b"x-forwarded-for", forwarded.encode())] if forwarded else []
    request = Request({"type": "http", "client": ("10.0.0.1", 1), "headers": headers})
    assert client_address(request, proxies) == address
