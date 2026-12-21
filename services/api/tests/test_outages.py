"""Requests the API cannot serve say why, and invalid questions never reach the services."""

from collections.abc import AsyncIterator
from uuid import uuid4

import httpx
import pytest

from abb_api.config import Settings
from abb_api.main import create_app

# Nothing listens on port 1, so every connection is refused at once.
UNREACHABLE = "postgresql+asyncpg://app_svc:unused@127.0.0.1:1/none"


@pytest.fixture
async def api() -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(Settings(database_url=UNREACHABLE, rag_url="http://127.0.0.1:1"))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://api") as client,
    ):
        yield client


async def test_an_unreachable_database_is_a_503_with_a_reason(api: httpx.AsyncClient) -> None:
    analytics = await api.get("/api/analytics/interactions")
    asked = await api.post(f"/api/conversations/{uuid4()}/messages", json={"question": "Salam"})
    for response in (analytics, asked):
        assert response.status_code == 503
        assert response.json() == {"detail": "The database is unavailable."}


@pytest.mark.parametrize("question", ["", "   \n\t ", "a" * 2001])
async def test_a_blank_or_overlong_question_is_refused(
    api: httpx.AsyncClient, question: str
) -> None:
    response = await api.post(f"/api/conversations/{uuid4()}/messages", json={"question": question})
    assert response.status_code == 422
