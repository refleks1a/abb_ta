"""Requests the RAG service cannot serve say why: no database, or no OpenAI key."""

import asyncio
from uuid import uuid4

import httpx
import pytest

from abb_rag.config import Settings
from abb_rag.embeddings import HashEmbedder
from abb_rag.main import create_app

# Nothing listens on port 1, so every connection is refused at once.
UNREACHABLE = "postgresql+asyncpg://rag_svc:unused@127.0.0.1:1/none"


async def _call(settings: Settings, method: str, path: str, **kwargs: object) -> httpx.Response:
    app = create_app(
        settings, embedder=None if settings.openai_api_key is None else HashEmbedder(8)
    )
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://rag") as rag,
    ):
        return await rag.request(method, path, **kwargs)  # type: ignore[arg-type]


async def test_questions_do_not_wait_behind_the_indexing() -> None:
    app = create_app(Settings(database_url=UNREACHABLE, OPENAI_API_KEY="sk-test"))
    async with app.router.lifespan_context(app):
        indexing, questions = app.state.indexer.embedder, app.state.question_embedder
        await indexing._budget.acquire(indexing._budget.per_minute)  # the minute is used up
        async with asyncio.timeout(1):
            await questions._budget.acquire(10)


async def test_an_unreachable_database_is_a_503_with_a_reason() -> None:
    settings = Settings(database_url=UNREACHABLE, OPENAI_API_KEY="sk-test")
    response = await _call(settings, "GET", "/v1/snapshots")
    assert response.status_code == 503
    assert response.json() == {"detail": "The database is unavailable."}


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/v1/search", {"query": "SWIFT"}),
        ("/v1/answer", {"dataset_id": str(uuid4()), "question": "SWIFT kodu?"}),
    ],
)
async def test_without_a_key_search_and_answers_say_why(path: str, body: dict[str, str]) -> None:
    settings = Settings(database_url=UNREACHABLE, OPENAI_API_KEY=None)
    response = await _call(settings, "POST", path, json=body)
    assert response.status_code == 503
    assert response.json()["detail"] == (
        "Search and answers are unavailable: OPENAI_API_KEY is not set for the RAG service."
    )
