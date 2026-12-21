"""POST /v1/answer streams status, sources, text and a checked `done`, against the Compose
PostgreSQL with an offline embedder and a scripted answer model."""

import asyncio
import json
import os
from collections.abc import AsyncIterator, Iterator
from typing import Any
from uuid import uuid4

import pytest
from alembic import command
from fastapi.testclient import TestClient
from rag_test_support import delete_test_snapshots, export_payload, upload, wait_ready

from abb_rag.answering import GenerationError, Usage
from abb_rag.config import Settings
from abb_rag.embeddings import HashEmbedder
from abb_rag.guardrails import DECLINED, NOT_FOUND, ModerationError
from abb_rag.main import create_app
from abb_rag.migrate import alembic_config

DATABASE_URL = os.environ.get("RAG_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not DATABASE_URL, reason="RAG_TEST_DATABASE_URL is not set"),
]


class ScriptedModel:
    """Streams the pieces it is given; raises when a piece is an exception."""

    model = "scripted-model"

    def __init__(self) -> None:
        self.pieces: list[str | Exception] = []
        self.prompts: list[str] = []
        self.safety_identifiers: list[str | None] = []

    async def stream(
        self, system: str, user: str, safety_identifier: str | None = None
    ) -> AsyncIterator[str | Usage]:
        self.prompts.append(user)
        self.safety_identifiers.append(safety_identifier)
        for piece in self.pieces:
            if isinstance(piece, Exception):
                raise piece
            await asyncio.sleep(0)
            yield piece
        yield Usage(input_tokens=120, output_tokens=12)


class ScriptedModerator:
    """Returns the verdict it is given, or raises it when it is an exception."""

    model = "scripted-moderation"

    def __init__(self) -> None:
        self.verdict: bool | Exception = False
        self.checked: list[str] = []

    async def flagged(self, text: str) -> bool:
        self.checked.append(text)
        await asyncio.sleep(0)
        if isinstance(self.verdict, Exception):
            raise self.verdict
        return self.verdict


@pytest.fixture(scope="module")
def model() -> ScriptedModel:
    return ScriptedModel()


@pytest.fixture(scope="module")
def moderator() -> ScriptedModerator:
    return ScriptedModerator()


@pytest.fixture(autouse=True)
def _allow(moderator: ScriptedModerator) -> None:
    moderator.verdict = False


@pytest.fixture(scope="module")
def client(model: ScriptedModel, moderator: ScriptedModerator) -> Iterator[TestClient]:
    assert DATABASE_URL
    command.upgrade(alembic_config(DATABASE_URL), "head")
    app = create_app(
        Settings(database_url=DATABASE_URL),
        embedder=HashEmbedder(1536),
        answer_model=model,
        moderator=moderator,
    )
    with TestClient(app) as test_client:
        yield test_client
    asyncio.run(delete_test_snapshots(DATABASE_URL))


@pytest.fixture(scope="module")
def dataset_id(client: TestClient) -> str:
    _, created = upload(client, export_payload(uuid4().hex))
    ready = wait_ready(client, created["dataset_id"])
    assert ready["status"] == "ready", ready
    return str(ready["dataset_id"])


def _events(client: TestClient, dataset_id: str, question: str) -> list[tuple[str, Any]]:
    events: list[tuple[str, Any]] = []
    with client.stream(
        "POST",
        "/v1/answer",
        json={"dataset_id": dataset_id, "question": question},
        headers={"X-Trace-Id": "trace-1"},
    ) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        name = ""
        for line in response.iter_lines():
            if line.startswith("event: "):
                name = line.removeprefix("event: ")
            elif line.startswith("data: "):
                events.append((name, json.loads(line.removeprefix("data: "))))
    return events


def test_answer_streams_sources_text_and_checked_citations(
    client: TestClient, dataset_id: str, model: ScriptedModel
) -> None:
    model.pieces = ["Kredit üzrə komissiya 2,5% (min. 2 AZN) ", "[1]. Səhv istinad [7]."]
    events = _events(client, dataset_id, "TamKart komissiyası nə qədərdir?")

    names = [name for name, _ in events]
    assert names == ["status", "sources", "status", "delta", "delta", "done"]
    assert events[0][1] == {"stage": "searching"}
    sources = events[1][1]["sources"]
    assert [source["number"] for source in sources] == list(range(1, len(sources) + 1))
    assert "Komissiya" in model.prompts[-1]

    done = events[-1][1]
    assert done["cited_passage_ids"] == [sources[0]["passage_id"]]  # [7] was never sent
    assert done["answer_found"] is True
    assert done["model"] == "scripted-model"
    assert done["usage"] == {"input_tokens": 120, "output_tokens": 12}
    assert done["timings"]["first_text_ms"] is not None
    assert done["timings"]["moderation_ms"] is not None
    assert (done["guardrail"], done["replacement"]) == (None, None)

    saved = client.get(f"/v1/passages/{sources[0]['passage_id']}").json()
    assert saved["text"] == sources[0]["text"]
    assert saved["dataset_id"] == dataset_id


@pytest.mark.parametrize(
    ("question", "reply", "language"),
    [
        # Typed without Azerbaijani letters; the reply has them, and decides.
        ("Bankin bas direktoru kimdir?", "Yüklənmiş məlumatlarda bu barədə məlumat yoxdur.", "az"),
        ("Who is the CEO?", "The data does not say who the CEO is.", "en"),
        ("Кто глава банка?", "В данных ABB об этом ничего нет, кроме TamKart Classic.", "ru"),
    ],
)
def test_an_answer_without_citations_is_replaced_in_the_replys_language(
    client: TestClient,
    dataset_id: str,
    model: ScriptedModel,
    question: str,
    reply: str,
    language: str,
) -> None:
    model.pieces = [reply, " (1)"]  # a bare number is no citation
    done = _events(client, dataset_id, question)[-1]
    assert done[0] == "done"
    assert (done[1]["cited_passage_ids"], done[1]["answer_found"]) == ([], False)
    assert done[1]["guardrail"] == "no_source"
    assert done[1]["replacement"] == NOT_FOUND[language]  # type: ignore[index]


def test_a_flagged_question_is_declined_before_the_model_sees_it(
    client: TestClient, dataset_id: str, model: ScriptedModel, moderator: ScriptedModerator
) -> None:
    moderator.verdict = True
    asked = len(model.prompts)
    events = _events(client, dataset_id, "Sizi və ailənizi öldürəcəyəm")

    assert [name for name, _ in events] == ["status", "done"]  # no sources, no text
    done = events[-1][1]
    assert done["guardrail"] == "moderation"
    assert done["replacement"] == DECLINED["az"]
    assert (done["answer_found"], done["cited_passage_ids"]) == (False, [])
    assert len(model.prompts) == asked
    assert moderator.checked[-1] == "Sizi və ailənizi öldürəcəyəm"


def test_a_failed_moderation_check_lets_the_question_through(
    client: TestClient, dataset_id: str, model: ScriptedModel, moderator: ScriptedModerator
) -> None:
    moderator.verdict = ModerationError("Moderation failed: APIConnectionError")
    model.pieces = ["Kredit üzrə 2,5% [1]."]
    done = _events(client, dataset_id, "TamKart komissiyası?")[-1][1]
    assert done["answer_found"] is True
    assert done["guardrail"] is None
    assert done["timings"]["moderation_ms"] is None


def test_the_safety_identifier_reaches_the_answer_model(
    client: TestClient, dataset_id: str, model: ScriptedModel
) -> None:
    model.pieces = ["Komissiya 2,5% [1]."]
    with client.stream(
        "POST",
        "/v1/answer",
        json={"dataset_id": dataset_id, "question": "Komissiya?", "safety_identifier": "ab12"},
    ) as response:
        response.read()
    assert model.safety_identifiers[-1] == "ab12"


def test_a_model_failure_ends_with_an_error_event(
    client: TestClient, dataset_id: str, model: ScriptedModel
) -> None:
    model.pieces = ["Kredit üzrə ", GenerationError("The answer model failed: RateLimitError")]
    events = _events(client, dataset_id, "Komissiya?")
    assert events[-1] == ("error", {"message": "The answer model failed: RateLimitError"})
    assert "done" not in [name for name, _ in events]


def test_unknown_or_unready_snapshots_are_refused_before_streaming(client: TestClient) -> None:
    response = client.post("/v1/answer", json={"dataset_id": str(uuid4()), "question": "?"})
    assert response.status_code == 404
    assert client.get(f"/v1/passages/{uuid4()}").status_code == 404
