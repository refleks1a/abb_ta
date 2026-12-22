"""Questions are stored when asked and updated once with how the answer ended: completed,
failed or interrupted. Runs against the Compose PostgreSQL (APP_TEST_DATABASE_URL) with
the RAG service replaced by scripted SSE responses."""

import asyncio
import json
import os
import re
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import httpx
import pytest
from alembic import command
from prometheus_client import REGISTRY
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from abb_api.chat import AnswerRecorder, fail_stale, relay
from abb_api.config import Settings
from abb_api.main import create_app
from abb_api.migrate import alembic_config
from abb_api.models import Conversation, Message
from abb_api.rag_client import RagClient, get_rag_client
from abb_contracts.base import Contract
from abb_contracts.chat import (
    AnswerStage,
    AnswerTimings,
    ComparedCard,
    ComparisonCell,
    ComparisonEvent,
    DeltaEvent,
    DoneEvent,
    ErrorEvent,
    Guardrail,
    MessageEvent,
    Place,
    PlacesEvent,
    ReplyType,
    RowEvent,
    SourcesEvent,
    StatusEvent,
    TokenUsage,
    ToolStep,
    encode_event,
)

DATABASE_URL = os.environ.get("APP_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not DATABASE_URL, reason="APP_TEST_DATABASE_URL is not set"),
]

DATASET_ID = uuid4()
PASSAGE_ID = uuid4()
SNAPSHOT = {
    "dataset_id": str(DATASET_ID),
    "status": "ready",
    "source": "upload",
    "checksum": "sha256:abc",
    "collected_at": "2026-12-20T10:00:00Z",
    "created_at": "2026-12-20T10:05:00Z",
    "published_at": "2026-12-20T10:06:00Z",
    "page_count": 1,
    "passage_count": 1,
    "embedded_count": 1,
    "embedding_model": "text-embedding-3-small",
    "embedding_dimensions": 1536,
    "error": None,
}
DONE = DoneEvent(
    cited_passage_ids=[PASSAGE_ID],
    answer_found=True,
    model="gpt-6-luna",
    prompt_version="1",
    usage=TokenUsage(input_tokens=900, output_tokens=40),
    timings=AnswerTimings(retrieval_ms=80.0, generation_ms=900.0, first_text_ms=300.0),
)

Script = list[Contract]


def _sse(events: Script) -> bytes:
    return b"".join(encode_event(event) for event in events)


SENT: list[dict[str, Any]] = []  # answer requests the API sent to the RAG service


def _rag(answer: Callable[[], httpx.Response]) -> RagClient:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == f"/v1/snapshots/{DATASET_ID}":
            return httpx.Response(200, json=SNAPSHOT)
        if request.url.path == f"/v1/snapshots/{DATASET_ID}/cards":
            card = {"card_id": "a", "name": request.url.params["language"], "card_type": "debit"}
            return httpx.Response(200, json={"cards": [card]})
        if request.url.path == "/v1/answer":
            assert request.headers["X-Trace-Id"]
            SENT.append(json.loads(request.content))
            return answer()
        return httpx.Response(404, json={"detail": "Not Found"})

    return RagClient(
        httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://rag")
    )


@pytest.fixture(scope="module")
def database_url() -> str:
    assert DATABASE_URL
    command.upgrade(alembic_config(DATABASE_URL), "head")
    return DATABASE_URL


@pytest.fixture(scope="module")
async def sessions(database_url: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(database_url)
    async with engine.begin() as connection:  # the test database holds only test data
        await connection.execute(text("TRUNCATE app.conversations CASCADE"))
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


@pytest.fixture
async def ask(sessions: async_sessionmaker[AsyncSession], database_url: str) -> Callable[..., Any]:
    """Run a question through the API against a scripted RAG answer."""
    app = create_app(Settings(database_url=database_url))

    async def run(answer: Callable[[], httpx.Response], question: str = "Komissiya?") -> Any:
        app.dependency_overrides[get_rag_client] = lambda: _rag(answer)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://api") as api,
        ):
            created = await api.post("/api/conversations", json={"dataset_id": str(DATASET_ID)})
            assert created.status_code == 201, created.text
            conversation_id = created.json()["conversation_id"]
            response = await api.post(
                f"/api/conversations/{conversation_id}/messages", json={"question": question}
            )
            return response, await _messages(sessions, UUID(conversation_id))

    return run


async def _messages(
    sessions: async_sessionmaker[AsyncSession], conversation_id: UUID
) -> list[Message]:
    async with sessions() as session:
        query = select(Message).where(Message.conversation_id == conversation_id)
        return list((await session.scalars(query)).all())


def _frames(body: str) -> list[tuple[str, dict[str, Any]]]:
    frames = []
    for block in body.strip().split("\n\n"):
        name, data = block.split("\n")
        frames.append((name.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return frames


async def test_a_completed_answer_is_stored_with_its_citations(ask: Callable[..., Any]) -> None:
    script: Script = [
        StatusEvent(stage=AnswerStage.SEARCHING),
        SourcesEvent(sources=[]),
        StatusEvent(stage=AnswerStage.WRITING),
        DeltaEvent(text="Komissiya 2,5% "),
        DeltaEvent(text="[1]."),
        DONE,
    ]
    response, [message] = await ask(lambda: httpx.Response(200, content=_sse(script)))

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    frames = _frames(response.text)
    assert [name for name, _ in frames] == [
        "message",
        "status",
        "sources",
        "status",
        "delta",
        "delta",
        "done",
    ]
    assert frames[0][1]["message_id"] == str(message.id)
    assert frames[0][1]["trace_id"] == message.trace_id

    assert message.status == "completed"
    assert message.answer == "Komissiya 2,5% [1]."
    assert message.cited_passage_ids == [PASSAGE_ID]
    assert message.answer_found is True
    assert (message.model, message.input_tokens, message.output_tokens) == ("gpt-6-luna", 900, 40)
    assert message.first_event_at is not None
    assert message.first_token_at is not None
    assert message.completed_at is not None
    assert message.timings["rag"]["first_text_ms"] == 300.0
    assert message.timings["total_ms"] >= 0
    assert message.error is None


async def test_an_error_event_marks_the_answer_failed(ask: Callable[..., Any]) -> None:
    script: Script = [
        StatusEvent(stage=AnswerStage.SEARCHING),
        DeltaEvent(text="Kredit "),
        ErrorEvent(message="The answer model failed: RateLimitError"),
    ]
    response, [message] = await ask(lambda: httpx.Response(200, content=_sse(script)))
    assert _frames(response.text)[-1] == (
        "error",
        {"message": "The answer model failed: RateLimitError"},
    )
    assert (message.status, message.answer) == ("failed", "Kredit ")
    assert message.error == "The answer model failed: RateLimitError"
    assert message.answer_found is None


async def test_a_stream_that_ends_early_is_failed_not_completed(ask: Callable[..., Any]) -> None:
    script: Script = [StatusEvent(stage=AnswerStage.SEARCHING), DeltaEvent(text="Kre")]
    response, [message] = await ask(lambda: httpx.Response(200, content=_sse(script)))
    assert _frames(response.text)[-1][0] == "error"
    assert message.status == "failed"
    assert message.error == "The answer stream ended before the answer was complete."


async def test_a_refusal_is_stored_and_returned_with_its_reason(ask: Callable[..., Any]) -> None:
    refusal = "Answering is unavailable: OPENAI_API_KEY is not set for the RAG service."
    response, [message] = await ask(lambda: httpx.Response(503, json={"detail": refusal}))
    assert (response.status_code, response.json()["detail"]) == (503, refusal)
    assert (message.status, message.error) == ("failed", refusal)


class _SlowStream:
    """An answer stream that sends a little text and then waits, as a model mid-answer."""

    def __init__(self) -> None:
        self.closed = False

    async def events(self) -> AsyncIterator[Contract]:
        yield StatusEvent(stage=AnswerStage.WRITING)
        yield DeltaEvent(text="Kredit üzrə ")
        await asyncio.Event().wait()
        yield DONE  # never reached

    async def aclose(self) -> None:
        self.closed = True


async def _streaming_message(sessions: async_sessionmaker[AsyncSession]) -> AnswerRecorder:
    conversation = Conversation(id=uuid4(), dataset_id=DATASET_ID)
    message = Message(
        id=uuid4(),
        conversation_id=conversation.id,
        interaction_type="question",
        question="Komissiya?",
        status="streaming",
        trace_id="trace",
        asked_at=datetime.now(UTC),
    )
    async with sessions() as session, session.begin():
        session.add(conversation)
        await session.flush()
        session.add(message)
    return AnswerRecorder(sessions, message.id, conversation.id, "trace", message.asked_at)


@pytest.mark.parametrize("how", ["browser closed the stream", "request was cancelled"])
async def test_a_stopped_answer_is_stored_as_interrupted(
    sessions: async_sessionmaker[AsyncSession], how: str
) -> None:
    recorder = await _streaming_message(sessions)
    stream = _SlowStream()
    opening = MessageEvent(
        question="Komissiya?",
        conversation_id=recorder.conversation_id,
        message_id=recorder.message_id,
        trace_id="trace",
    )
    frames = relay(stream, recorder, opening)  # type: ignore[arg-type]

    received = [await anext(frames) for _ in range(3)]  # message, status, the first text
    assert b"Kredit" in received[-1]
    if how == "browser closed the stream":
        await frames.aclose()
    else:

        async def next_frame() -> bytes:
            return await anext(frames)

        task = asyncio.create_task(next_frame())
        await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    assert stream.closed  # the RAG stream is closed, which stops the model
    async with sessions() as session:
        message = await session.get(Message, recorder.message_id)
    assert message is not None
    assert (message.status, message.answer, message.answer_found) == (
        "interrupted",
        "Kredit üzrə ",
        None,
    )
    assert message.completed_at is not None


async def test_analytics_count_outcomes_per_bucket(
    ask: Callable[..., Any], database_url: str
) -> None:
    not_found = DONE.model_copy(update={"cited_passage_ids": [], "answer_found": False})
    await ask(lambda: httpx.Response(200, content=_sse([DeltaEvent(text="2,5% [1]."), DONE])))
    await ask(lambda: httpx.Response(200, content=_sse([DeltaEvent(text="Yoxdur."), not_found])))
    await ask(lambda: httpx.Response(200, content=_sse([ErrorEvent(message="failed")])))

    app = create_app(Settings(database_url=database_url))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://api") as api,
    ):
        stats = (
            await api.get(
                "/api/analytics/interactions", params={"bucket": "day", "tz": "Asia/Baku"}
            )
        ).json()
        hourly = (
            await api.get("/api/analytics/interactions", params={"days": 1, "tz": "Asia/Kolkata"})
        ).json()
        refused = await api.get("/api/analytics/interactions", params={"tz": "Mars/Base"})

    totals = stats["totals"]
    assert totals["total"] == sum(bucket["total"] for bucket in stats["buckets"])
    assert totals["completed"] >= 2
    assert totals["not_found"] >= 1
    assert totals["failed"] >= 1
    assert totals["median_first_text_ms"] is not None
    # Day buckets start at midnight in the viewer's time zone, and none is skipped:
    # seven days back from today spans eight calendar days.
    starts = [datetime.fromisoformat(bucket["start"]) for bucket in stats["buckets"]]
    assert len(starts) == 8
    assert all(start.astimezone(ZoneInfo("Asia/Baku")).hour == 0 for start in starts)
    assert all(later - earlier == timedelta(days=1) for earlier, later in pairwise(starts))
    # Hour buckets follow the viewer's clock, also at a half-hour offset, and cover the day.
    hours = [datetime.fromisoformat(bucket["start"]) for bucket in hourly["buckets"]]
    assert len(hours) in {24, 25}
    assert all(hour.astimezone(ZoneInfo("Asia/Kolkata")).minute == 0 for hour in hours)
    assert hourly["totals"]["total"] == sum(bucket["total"] for bucket in hourly["buckets"])
    assert sum(bucket["total"] == 0 for bucket in hourly["buckets"]) >= 1
    assert refused.status_code == 422


async def test_unfinished_answers_are_failed_once_they_are_old(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    """A crash leaves a message `streaming`; the sweep fails it, but not a recent one."""
    conversation = Conversation(id=uuid4(), dataset_id=DATASET_ID)
    now = datetime.now(UTC)
    old, recent = uuid4(), uuid4()
    async with sessions() as session, session.begin():
        session.add(conversation)
        await session.flush()
        for message_id, asked_at in ((old, now - timedelta(minutes=6)), (recent, now)):
            session.add(
                Message(
                    id=message_id,
                    conversation_id=conversation.id,
                    interaction_type="question",
                    question="Komissiya?",
                    status="streaming",
                    asked_at=asked_at,
                )
            )

    assert await fail_stale(sessions) >= 1

    async with sessions() as session:
        stale = await session.get(Message, old)
        live = await session.get(Message, recent)
    assert stale is not None
    assert live is not None
    assert (stale.status, live.status) == ("failed", "streaming")
    assert stale.error


async def test_card_numbers_and_ibans_never_leave_the_api(ask: Callable[..., Any]) -> None:
    question = "Kartım 4111 1111 1111 1111 və hesabım GB82 WEST 1234 5698 7654 32 bloklanıb?"
    cleaned = "Kartım [card number removed] və hesabım [IBAN removed] bloklanıb?"
    response, [message] = await ask(
        lambda: httpx.Response(200, content=_sse([DeltaEvent(text="Zəng edin [1]."), DONE])),
        question=question,
    )
    opening = _frames(response.text)[0][1]
    assert (opening["question"], opening["redactions"]) == (cleaned, ["card_number", "iban"])
    assert (message.question, message.redactions) == (cleaned, ["card_number", "iban"])
    assert SENT[-1]["question"] == cleaned
    # OpenAI learns a stable hash of the conversation, never its ID or the person.
    identifier = SENT[-1]["safety_identifier"]
    assert re.fullmatch(r"[0-9a-f]{32}", identifier)
    assert identifier != str(message.conversation_id).replace("-", "")


async def test_a_replaced_answer_is_stored_with_the_models_text(ask: Callable[..., Any]) -> None:
    replaced = DONE.model_copy(
        update={
            "cited_passage_ids": [],
            "answer_found": False,
            "guardrail": Guardrail.NO_SOURCE,
            "replacement": "The uploaded ABB data doesn't contain an answer to this.",
        }
    )
    _, [message] = await ask(
        lambda: httpx.Response(200, content=_sse([DeltaEvent(text="Probably 3%."), replaced]))
    )
    assert message.status == "completed"
    assert message.answer == "The uploaded ABB data doesn't contain an answer to this."
    assert (message.model_answer, message.guardrail) == ("Probably 3%.", "no_source")


async def test_recent_questions_page_and_filter_by_outcome(
    ask: Callable[..., Any], database_url: str
) -> None:
    declined = DONE.model_copy(
        update={
            "cited_passage_ids": [],
            "answer_found": False,
            "guardrail": Guardrail.MODERATION,
            "replacement": "I can't help with that.",
        }
    )
    await ask(lambda: httpx.Response(200, content=_sse([DeltaEvent(text="2,5% [1]."), DONE])))
    await ask(lambda: httpx.Response(200, content=_sse([declined])), question="Threat")
    await ask(lambda: httpx.Response(200, content=_sse([ErrorEvent(message="failed")])))

    app = create_app(Settings(database_url=database_url))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://api") as api,
    ):
        first = (await api.get("/api/messages", params={"limit": 2})).json()
        second = (
            await api.get("/api/messages", params={"limit": 2, "before": first["next_before"]})
        ).json()
        only = (
            await api.get("/api/messages", params=[("outcome", "declined"), ("outcome", "failed")])
        ).json()
        stats = (await api.get("/api/analytics/interactions", params={"bucket": "day"})).json()
        too_many = await api.get("/api/messages", params={"limit": 101})
        unknown = await api.get("/api/messages", params={"before": str(uuid4())})

    newest = first["questions"] + second["questions"]
    assert [item["outcome"] for item in newest[:3]] == ["failed", "declined", "answered"]
    times = [item["asked_at"] for item in newest]
    assert times == sorted(times, reverse=True)
    assert len({item["message_id"] for item in newest}) == len(newest)  # pages do not overlap
    assert {item["outcome"] for item in only["questions"]} == {"declined", "failed"}
    assert newest[1]["answer"] == "I can't help with that."
    assert stats["totals"]["declined"] >= 1
    # Declined questions are not also counted as "not found".
    assert (
        stats["totals"]["completed"] >= stats["totals"]["not_found"] + stats["totals"]["declined"]
    )
    assert too_many.status_code == 422
    assert unknown.status_code == 404


@pytest.fixture
async def converse(
    sessions: async_sessionmaker[AsyncSession], database_url: str
) -> Callable[..., Any]:
    """Ask several questions in one conversation; each comes with its scripted answer."""
    app = create_app(Settings(database_url=database_url))

    async def run(*turns: tuple[dict[str, Any], Script]) -> list[Message]:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://api") as api,
        ):
            conversation_id = None
            for body, script in turns:
                reply = httpx.Response(200, content=_sse(script))
                app.dependency_overrides[get_rag_client] = lambda reply=reply: _rag(lambda: reply)
                if conversation_id is None:
                    created = await api.post(
                        "/api/conversations", json={"dataset_id": str(DATASET_ID)}
                    )
                    conversation_id = created.json()["conversation_id"]
                path = f"/api/conversations/{conversation_id}/messages"
                assert (await api.post(path, json=body)).status_code == 200
        messages = await _messages(sessions, UUID(conversation_id))
        return sorted(messages, key=lambda message: message.asked_at)

    return run


CLARIFIED = DONE.model_copy(
    update={
        "cited_passage_ids": [],
        "answer_found": False,
        "reply_type": ReplyType.CLARIFICATION,
        "options": ["TamKart Gold", "TamKart Max"],
    }
)


async def test_the_last_turns_go_with_a_question_but_never_a_declined_one(
    converse: Callable[..., Any],
) -> None:
    declined = DONE.model_copy(
        update={
            "cited_passage_ids": [],
            "answer_found": False,
            "guardrail": Guardrail.MODERATION,
            "replacement": "I can't help with that.",
        }
    )
    answered: Script = [DeltaEvent(text="2,5% [1]."), DONE]
    first = len(SENT)
    await converse(
        ({"question": "One?"}, answered),
        ({"question": "Threat"}, [declined]),
        ({"question": "Cut off"}, [ErrorEvent(message="failed")]),  # no reply: maybe unscreened
        ({"question": "Two?"}, answered),
        ({"question": "Which?"}, [DeltaEvent(text="Which card do you mean?"), CLARIFIED]),
        ({"question": "TamKart Max"}, answered),
        ({"question": "Last?"}, answered),
    )
    histories = [
        [(turn["question"], turn["options"]) for turn in request["history"]]
        for request in SENT[first:]
    ]
    options = ["TamKart Gold", "TamKart Max"]
    assert histories[0] == []
    assert histories[3] == [("One?", [])]
    assert histories[5] == [("One?", []), ("Two?", []), ("Which?", options)]
    assert histories[6] == [("Two?", []), ("Which?", options), ("TamKart Max", [])]
    assert SENT[-1]["history"][0]["answer"] == "2,5% [1]."


async def test_a_clarification_is_its_own_outcome(
    ask: Callable[..., Any], database_url: str
) -> None:
    script: Script = [DeltaEvent(text="Which card do you mean?"), CLARIFIED]
    _, [message] = await ask(lambda: httpx.Response(200, content=_sse(script)))
    assert (message.reply_type, message.options) == (
        "clarification",
        ["TamKart Gold", "TamKart Max"],
    )
    app = create_app(Settings(database_url=database_url))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://api") as api,
    ):
        [listed] = (await api.get("/api/messages?outcome=clarified&limit=1")).json()["questions"]
        not_found = (await api.get("/api/messages", params={"outcome": "not_found"})).json()
        totals = (await api.get("/api/analytics/interactions")).json()["totals"]
    assert (listed["message_id"], listed["outcome"]) == (str(message.id), "clarified")
    assert listed["options"] == ["TamKart Gold", "TamKart Max"]
    assert str(message.id) not in {item["message_id"] for item in not_found["questions"]}
    assert totals["clarified"] >= 1
    assert totals["completed"] >= sum(totals[key] for key in ("not_found", "declined", "clarified"))


async def test_a_comparison_is_stored_as_a_table_and_as_text(
    converse: Callable[..., Any],
) -> None:
    cards = [ComparedCard(card_id="gold", name="Gold"), ComparedCard(card_id="max", name="Max")]
    row = RowEvent(
        attribute="Rate",
        cells=[
            ComparisonCell(text="22%", cited_passage_ids=[PASSAGE_ID]),
            ComparisonCell(text="Not found in the uploaded data", cited_passage_ids=[]),
        ],
    )
    done = DONE.model_copy(
        update={
            "reply_type": ReplyType.COMPARISON,
            "resolved_query": "gold max",
            "steps": [ToolStep(tool="compare_cards", detail="Gold / Max", duration_ms=5.0)],
        }
    )
    [message] = await converse(
        (
            {"question": "Compare", "compare": ["gold", "max"]},
            [
                DeltaEvent(text="Let me compare. "),  # dropped: written before the tool
                StatusEvent(stage=AnswerStage.COMPARING),
                ComparisonEvent(cards=cards),
                row,
                done,
            ],
        )
    )
    assert SENT[-1]["compare"] == ["gold", "max"]
    assert message.answer == "Rate: Gold: 22%; Max: Not found in the uploaded data"
    assert message.comparison is not None
    assert message.comparison["rows"][0]["cells"][0]["text"] == "22%"
    assert (message.interaction_type, message.reply_type) == ("comparison", "comparison")
    assert message.resolved_query == "gold max"
    assert message.timings["steps"][0]["tool"] == "compare_cards"
    assert message.first_token_at is not None


async def test_cards_are_forwarded_in_the_language_asked_for(database_url: str) -> None:
    app = create_app(Settings(database_url=database_url))
    app.dependency_overrides[get_rag_client] = lambda: _rag(lambda: httpx.Response(500))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://api") as api,
    ):
        path = f"/api/snapshots/{DATASET_ID}/cards"
        assert (await api.get(path, params={"language": "az"})).json()["cards"][0]["name"] == "az"
        assert (await api.get(path, params={"language": "de"})).status_code == 422


async def test_a_question_made_longer_by_its_markers_is_still_answered(
    converse: Callable[..., Any],
) -> None:
    """Markers can be longer than the numbers they replace, here past 2,000 characters."""
    question = "4222222222222 " * 142
    answered: Script = [DeltaEvent(text="2,5% [1]."), DONE]
    first, _ = await converse(({"question": question}, answered), ({"question": "?"}, answered))
    assert len(first.question) > 2000
    assert first.status == "completed"
    assert SENT[-1]["history"][0]["question"] == first.question


async def test_line_separators_in_an_answer_do_not_cut_its_event_short(
    ask: Callable[..., Any],
) -> None:
    """Scraped text holds Unicode line separators, which httpx reads as line ends."""
    text = "Keşbek\u2028300 AZN\u2029aylıq\x85[1]."
    script: Script = [DeltaEvent(text=text), DONE]
    response, [message] = await ask(lambda: httpx.Response(200, content=_sse(script)))
    assert message.status == "completed"
    assert message.answer == text
    assert _frames(response.text)[1] == ("delta", {"text": text})


def _places(near_user: bool) -> Script:
    place = Place(
        passage_id=PASSAGE_ID,
        name="ATM 1",
        address="Yasamal r., 9",
        distance_m=310,
        count=1,
        features=["cash-in"],
        opening_hours=[],
        phones=[],
        latitude=40.38,
        longitude=49.8,
    )
    title = "ABB ATMs nearest to you" if near_user else "Yasamal: nearest ABB ATMs"
    found = PlacesEvent(title=title, note=None, near_user=near_user, places=[place])
    return [
        StatusEvent(stage=AnswerStage.LOCATING),
        found,
        DONE.model_copy(update={"reply_type": ReplyType.PLACES}),
    ]


async def test_places_in_an_area_are_stored(converse: Callable[..., Any]) -> None:
    [message] = await converse(({"question": "ATMs in Yasamal?"}, _places(near_user=False)))
    assert message.answer == "Yasamal: nearest ABB ATMs\n1. Yasamal r., 9 (0.3 km; cash-in)"
    assert (message.reply_type, message.cited_passage_ids) == ("places", [PASSAGE_ID])


async def test_nothing_about_a_shared_location_is_stored(
    converse: Callable[..., Any], database_url: str, caplog: pytest.LogCaptureFixture
) -> None:
    """Neither the position nor the list: the closest ATMs would tell where the user was."""
    location = {"latitude": 40.37891, "longitude": 49.80456}
    with caplog.at_level("DEBUG"):
        [message] = await converse(
            ({"question": "Nearest ATM?", "location": location}, _places(near_user=True))
        )
    assert SENT[-1]["location"] == location  # used for this one answer
    assert message.answer == "ABB ATMs nearest to you"
    assert (message.cited_passage_ids, message.answer_found) == ([], True)
    engine = create_async_engine(database_url)
    async with engine.connect() as connection:
        row = await connection.execute(
            text("SELECT to_jsonb(m)::text FROM app.messages m WHERE id = :id"), {"id": message.id}
        )
        stored = str(row.scalar_one())
    await engine.dispose()
    for secret in ("40.37891", "49.80456", "Yasamal", str(PASSAGE_ID)):
        assert secret not in stored
        assert secret not in "".join(str(vars(record)) for record in caplog.records)


async def test_asking_where_to_look_counts_as_asking_back(
    ask: Callable[..., Any], database_url: str
) -> None:
    done = CLARIFIED.model_copy(update={"reply_type": ReplyType.LOCATION_REQUEST, "options": []})
    script: Script = [DeltaEvent(text="Where should I look?"), done]
    _, [message] = await ask(lambda: httpx.Response(200, content=_sse(script)))
    app = create_app(Settings(database_url=database_url))
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://api") as api,
    ):
        [listed] = (await api.get("/api/messages?outcome=clarified&limit=1")).json()["questions"]
        missing = (await api.get("/api/messages?outcome=not_found&limit=100")).json()["questions"]
    assert (listed["message_id"], listed["outcome"]) == (str(message.id), "clarified")
    assert str(message.id) not in {item["message_id"] for item in missing}


async def test_every_answer_is_counted_by_how_it_ended(ask: Callable[..., Any]) -> None:
    def counted(name: str, **labels: str) -> float:
        return REGISTRY.get_sample_value(name, labels) or 0

    scripts: dict[str, Script] = {
        "answered": [DeltaEvent(text="2,5% [1]."), DONE],
        "clarified": [DeltaEvent(text="Which card do you mean?"), CLARIFIED],
        "failed": [ErrorEvent(message="failed")],
    }
    route = "/api/conversations/{conversation_id}/messages"
    requests = {"method": "POST", "route": route, "status": "200"}
    asked = counted("abb_http_requests_total", **requests)
    for outcome, script in scripts.items():
        before = counted("abb_answers_total", outcome=outcome)
        await ask(lambda script=script: httpx.Response(200, content=_sse(script)))
        assert counted("abb_answers_total", outcome=outcome) == before + 1
    # One series per route, whatever the conversation.
    assert counted("abb_http_requests_total", **requests) == asked + 3
    routes = {
        sample.labels["route"]
        for metric in REGISTRY.collect()
        if metric.name == "abb_http_requests"
        for sample in metric.samples
    }
    assert not [name for name in routes if re.search(r"[0-9a-f]{8}-", name)]


async def test_a_stored_question_leads_to_its_trace(ask: Callable[..., Any]) -> None:
    script: Script = [DeltaEvent(text="2,5% [1]."), DONE]
    response, [message] = await ask(lambda: httpx.Response(200, content=_sse(script)))
    assert re.fullmatch(r"[0-9a-f]{32}", message.trace_id or "")
    assert _frames(response.text)[0][1]["trace_id"] == message.trace_id
