"""Conversations belong to whoever started them; a guest's move to their account once."""

import json
import os
from collections.abc import AsyncIterator, Callable
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from account_support import OPERATOR, TestKeys, account, accounts_settings
from alembic import command
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from abb_api.main import create_app
from abb_api.migrate import alembic_config
from abb_api.rag_client import RagClient, get_rag_client
from abb_contracts.chat import AnswerTimings, DeltaEvent, DoneEvent, encode_event

DATABASE_URL = os.environ.get("APP_TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not DATABASE_URL, reason="APP_TEST_DATABASE_URL is not set"),
]

DATASET_ID = uuid4()
SNAPSHOT = {
    "dataset_id": str(DATASET_ID),
    "status": "ready",
    "source": "upload",
    "checksum": "sha256:abc",
    "collected_at": None,
    "created_at": "2026-12-20T10:05:00Z",
    "published_at": None,
    "page_count": 1,
    "passage_count": 1,
    "embedded_count": 1,
    "embedding_model": "m",
    "embedding_dimensions": 8,
    "error": None,
}
DONE = DoneEvent(
    cited_passage_ids=[uuid4()],
    answer_found=True,
    model="m",
    prompt_version="1",
    usage=None,
    timings=AnswerTimings(retrieval_ms=1, generation_ms=1, first_text_ms=1),
)
SENT: list[httpx.Request] = []


def _rag(request: httpx.Request) -> httpx.Response:
    SENT.append(request)
    if request.url.path == "/v1/answer":
        body = encode_event(DeltaEvent(text="30 AZN [1].")) + encode_event(DONE)
        return httpx.Response(200, content=body)
    if request.url.path == "/v1/refresh":
        job = {
            "job_id": str(uuid4()),
            "stage": "queued",
            "step": None,
            "done": 0,
            "total": 0,
            "created_at": "2026-12-22T10:00:00Z",
            "finished_at": None,
            "dataset_id": None,
            "error": None,
        }
        if request.method == "POST":
            return httpx.Response(202, json=job)
        return httpx.Response(200, json={"job": job})
    if request.method == "POST" and request.url.path == "/v1/snapshots":
        if request.url.params.get("reuse_only") == "true" and request.content != b"known":
            return httpx.Response(403, json={"detail": "only an operator can index a new one."})
        return httpx.Response(200 if request.content == b"known" else 202, json=SNAPSHOT)
    return httpx.Response(200, json=SNAPSHOT)


@pytest.fixture(scope="module")
def database_url() -> str:
    assert DATABASE_URL
    command.upgrade(alembic_config(DATABASE_URL), "head")
    return DATABASE_URL


@pytest.fixture
async def api(database_url: str) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(accounts_settings(database_url), TestKeys())
    app.dependency_overrides[get_rag_client] = lambda: RagClient(
        httpx.AsyncClient(transport=httpx.MockTransport(_rag), base_url="http://rag")
    )
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://api") as client,
    ):
        yield client


def guest() -> dict[str, str]:
    return {"X-Guest-Id": str(uuid4())}


async def _start(api: httpx.AsyncClient, who: dict[str, str], question: str = "Fee?") -> str:
    created = await api.post(
        "/api/conversations", json={"dataset_id": str(DATASET_ID)}, headers=who
    )
    assert created.status_code == 201, created.text
    conversation_id = str(created.json()["conversation_id"])
    assert (await _ask(api, who, conversation_id, question)).status_code == 200
    return conversation_id


async def _ask(
    api: httpx.AsyncClient, who: dict[str, str], conversation_id: str, question: str = "Rate?"
) -> httpx.Response:
    path = f"/api/conversations/{conversation_id}/messages"
    return await api.post(path, json={"question": question}, headers=who)


async def _mine(api: httpx.AsyncClient, who: dict[str, str]) -> list[str]:
    response = await api.get("/api/conversations", headers=who)
    return [item["conversation_id"] for item in response.json()["conversations"]]


async def test_nobody_reaches_another_persons_conversation(api: httpx.AsyncClient) -> None:
    owners = {"a guest": guest(), "an account": account("a"), "the operator": account(OPERATOR)}
    others = {**owners, "another guest": guest(), "another account": account("b"), "nobody": {}}
    for owner, who in owners.items():
        conversation_id = await _start(api, who, "What is the fee?")
        assert conversation_id in await _mine(api, who)
        read = await api.get(f"/api/conversations/{conversation_id}", headers=who)
        assert [m["question"] for m in read.json()["messages"]] == ["What is the fee?"]
        for other, them in others.items():
            if other == owner:
                continue
            assert conversation_id not in await _mine(api, them), (owner, other)
            read = await api.get(f"/api/conversations/{conversation_id}", headers=them)
            asked = await _ask(api, them, conversation_id)
            # The same answer as for one that does not exist, so nothing is given away.
            assert (read.status_code, asked.status_code) == (404, 404), (owner, other)
            assert read.json() == {"detail": "No such conversation."}


async def test_the_list_is_titled_and_latest_first(api: httpx.AsyncClient) -> None:
    who = guest()
    first, second = await _start(api, who, "First?"), await _start(api, who, "Second?")
    assert await _mine(api, who) == [second, first]
    await _ask(api, who, first, "And then?")
    listed = (await api.get("/api/conversations", headers=who)).json()["conversations"]
    assert [(item["title"], item["questions"]) for item in listed] == [
        ("First?", 2),
        ("Second?", 1),
    ]


async def test_a_guests_conversations_move_to_the_account_once(api: httpx.AsyncClient) -> None:
    before, name = guest(), f"account-{uuid4()}"
    conversation_id = await _start(api, before)
    signed_in = account(name)

    claimed = await api.post("/api/me/claim", headers={**signed_in, **before})
    assert claimed.json() == {"moved": 1}
    assert await _mine(api, signed_in) == [conversation_id]
    assert (await _ask(api, signed_in, conversation_id)).status_code == 200
    # The guest ID is spent: it sees nothing, starts nothing, and cannot be handed over again.
    assert await _mine(api, before) == []
    refused = await api.post(
        "/api/conversations", json={"dataset_id": str(DATASET_ID)}, headers=before
    )
    assert refused.status_code == 409
    again = await api.post("/api/me/claim", headers={**account("thief"), **before})
    assert again.json() == {"moved": 0}
    assert await _mine(api, signed_in) == [conversation_id]


async def test_a_claim_needs_both_an_account_and_a_guest(api: httpx.AsyncClient) -> None:
    assert (await api.post("/api/me/claim", headers=guest())).status_code == 401
    assert (await api.post("/api/me/claim", headers=account())).status_code == 422
    weak = {**account(), "X-Guest-Id": "1"}
    assert (await api.post("/api/me/claim", headers=weak)).status_code == 422


@pytest.mark.parametrize("path", ["/api/messages", "/api/analytics/interactions"])
async def test_only_an_operator_sees_everyones_questions(api: httpx.AsyncClient, path: str) -> None:
    await _start(api, guest())
    assert (await api.get(path)).status_code == 401
    assert (await api.get(path, headers=guest())).status_code == 401
    assert (await api.get(path, headers=account("a"))).status_code == 403
    assert (await api.get(path, headers=account(OPERATOR))).status_code == 200


async def test_only_an_operator_indexes_a_new_export(api: httpx.AsyncClient) -> None:
    async def upload(content: bytes, who: dict[str, str]) -> int:
        return (await api.post("/api/snapshots", content=content, headers=who)).status_code

    for who in ({}, guest(), account("a")):
        assert await upload(b"known", who) == 200  # already indexed: open to everyone
        assert await upload(b"new", who) == 403
    assert await upload(b"new", account(OPERATOR)) == 202


async def test_a_conversation_needs_an_owner(api: httpx.AsyncClient) -> None:
    body = {"dataset_id": str(DATASET_ID)}
    assert (await api.post("/api/conversations", json=body)).status_code == 401
    weak = {"X-Guest-Id": "guest"}
    assert (await api.post("/api/conversations", json=body, headers=weak)).status_code == 401


async def test_the_page_gets_the_public_settings(api: httpx.AsyncClient) -> None:
    config = (await api.get("/api/config")).json()
    assert config == {
        "auth": {
            "api_key": "public-key",
            "auth_domain": "abb-test.firebaseapp.com",
            "project_id": "abb-test",
            "app_id": "1:1:web:1",
        }
    }


@pytest.mark.parametrize("method", ["GET", "POST"])
async def test_only_an_operator_refreshes(api: httpx.AsyncClient, method: str) -> None:
    async def call(who: dict[str, str]) -> int:
        return (await api.request(method, "/api/refresh", headers=who)).status_code

    assert [await call({}), await call(guest()), await call(account("a"))] == [401, 401, 403]
    assert await call(account(OPERATOR)) == (200 if method == "GET" else 202)


async def test_no_email_or_guest_id_is_stored_and_openai_gets_one_name_per_asker(
    api: httpx.AsyncClient,
) -> None:
    assert DATABASE_URL
    who = guest()
    ids = [await _start(api, who), await _start(api, who), await _start(api, account("a"))]
    engine = create_async_engine(DATABASE_URL)
    async with engine.connect() as connection:
        rows = await connection.execute(
            text("SELECT to_jsonb(c)::text FROM app.conversations c WHERE id = ANY(:ids)"),
            {"ids": [UUID(value) for value in ids]},
        )
        stored = " ".join(rows.scalars())
    await engine.dispose()
    assert who["X-Guest-Id"] not in stored
    assert "never-stored@example.com" not in stored
    assert '"user:a"' in stored
    answers = [json.loads(r.content) for r in SENT if r.url.path == "/v1/answer"][-3:]
    names = [answer["safety_identifier"] for answer in answers]
    assert names[0] == names[1] != names[2]


async def test_conversations_from_before_accounts_are_only_the_operators_to_see(
    api: httpx.AsyncClient, make_ownerless: Callable[[], Any]
) -> None:
    conversation_id = await make_ownerless()
    for who in ({}, guest(), account("a"), account(OPERATOR)):
        read = await api.get(f"/api/conversations/{conversation_id}", headers=who)
        assert read.status_code == 404
    questions = (await api.get("/api/messages", headers=account(OPERATOR))).json()["questions"]
    assert conversation_id in {item["conversation_id"] for item in questions}


@pytest.fixture
def make_ownerless() -> Callable[[], Any]:
    async def make() -> str:
        assert DATABASE_URL
        engine = create_async_engine(DATABASE_URL)
        conversation_id = uuid4()
        async with engine.begin() as connection:
            await connection.execute(
                text("INSERT INTO app.conversations (id, dataset_id) VALUES (:id, :dataset)"),
                {"id": conversation_id, "dataset": DATASET_ID},
            )
            await connection.execute(
                text(
                    "INSERT INTO app.messages (id, conversation_id, interaction_type, question,"
                    " answer, cited_passage_ids, status, timings)"
                    " VALUES (:id, :c, 'question', 'Old?', 'Yes', '{}', 'completed', '{}')"
                ),
                {"id": uuid4(), "c": conversation_id},
            )
        await engine.dispose()
        return str(conversation_id)

    return make
