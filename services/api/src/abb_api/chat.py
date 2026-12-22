"""Relay an answer from the RAG service to the browser, and record how it ended.

Every question is stored when it is asked (`streaming`) and updated exactly once when the
stream ends:

- `completed`: the RAG service sent `done`;
- `failed`: it sent `error`, refused the request, or the stream broke;
- `interrupted`: the browser stopped reading first (Stop button, closed tab).

A partial answer is kept with its status, so analytics never count it as a success.
"""

import asyncio
import hashlib
import logging
import time
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import anyio
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from abb_api.limits import forget_old
from abb_api.models import Conversation, Message
from abb_api.rag_client import AnswerStream, RagUnavailableError
from abb_api.telemetry import ANSWER_SECONDS, ANSWERS, FIRST_TEXT
from abb_contracts.chat import (
    MAX_TURN_ANSWER,
    MAX_TURNS,
    AnswerStage,
    Comparison,
    ComparisonEvent,
    DeltaEvent,
    DoneEvent,
    ErrorEvent,
    Guardrail,
    MessageEvent,
    PastTurn,
    PlacesEvent,
    ReplyType,
    RowEvent,
    StatusEvent,
    encode_event,
)

log = logging.getLogger(__name__)

# No answer streams this long. If one ever did, its own record would correct the status.
STALE_AFTER = timedelta(minutes=5)
SWEEP_EVERY_SECONDS = 60


def safety_identifier(conversation: Conversation) -> str:
    """A stable name for the asker that reveals nothing about them, sent to OpenAI so any
    misuse is attributed to that one asker: the account or guest, or the conversation when it
    has no owner."""
    asker = conversation.owner or str(conversation.id)
    return hashlib.sha256(f"abb-assistant:{asker}".encode()).hexdigest()[:32]


async def recent_turns(session: AsyncSession, conversation_id: UUID) -> list[PastTurn]:
    """The conversation's last turns, oldest first, as context for its next question.

    Only turns with a reply count, and never a declined one: a question without a reply may
    have been stopped or failed before it was screened, and flagged text must not reach the
    answer model through the history."""
    query = (
        select(Message)
        .where(
            Message.conversation_id == conversation_id,
            Message.status != "streaming",
            Message.answer != "",
            Message.guardrail.is_distinct_from(Guardrail.MODERATION),
        )
        .order_by(Message.asked_at.desc(), Message.id.desc())
        .limit(MAX_TURNS)
    )
    turns = list((await session.scalars(query)).all())
    return [
        PastTurn(question=turn.question, answer=turn.answer[:MAX_TURN_ANSWER], options=turn.options)
        for turn in reversed(turns)
    ]


def comparison_text(comparison: Comparison) -> str:
    """A comparison as plain text: one line per attribute, for the history and the table of
    recent questions."""
    names = [card.name for card in comparison.cards]
    return "\n".join(
        f"{row.attribute}: "
        + "; ".join(f"{name}: {cell.text}" for name, cell in zip(names, row.cells, strict=False))
        for row in comparison.rows
    )


def places_text(event: PlacesEvent) -> str:
    """A list of places as plain text, for the history and the table of recent questions.
    What is near the user is left out: the five closest ATMs would tell where they were."""
    lines = [event.title, *([event.note] if event.note else [])]
    if event.near_user:
        return "\n".join(lines)
    for number, place in enumerate(event.places, 1):
        details = [f"{place.distance_m / 1000:.1f} km", *place.features, *place.opening_hours]
        lines.append(f"{number}. {place.address or place.name} ({'; '.join(details)})")
    return "\n".join(lines)


class AnswerRecorder:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        message_id: UUID,
        conversation_id: UUID,
        trace_id: str,
        asked_at: datetime,
    ) -> None:
        self.sessions = sessions
        self.message_id = message_id
        self.conversation_id = conversation_id
        self.trace_id = trace_id
        self.asked_at = asked_at
        self._started = time.perf_counter()
        self.parts: list[str] = []
        self.columns: ComparisonEvent | None = None
        self.rows: list[RowEvent] = []
        self.places: PlacesEvent | None = None
        self.done: DoneEvent | None = None
        self.error: str | None = None
        self.first_event_at: datetime | None = None
        self.first_token_at: datetime | None = None
        self._recorded = False

    @property
    def status(self) -> str:
        if self.done is not None:
            return "completed"
        return "failed" if self.error is not None else "interrupted"

    @property
    def outcome(self) -> str:
        """How the metrics count it, with the names of the operator's table."""
        done = self.done
        if done is None:
            return "failed" if self.error is not None else "stopped"
        if done.guardrail is Guardrail.MODERATION:
            return "declined"
        if done.reply_type in (ReplyType.CLARIFICATION, ReplyType.LOCATION_REQUEST):
            return "clarified"
        return "answered" if done.answer_found else "not_found"

    def observe(self, event: object) -> None:
        now = datetime.now(UTC)
        self.first_event_at = self.first_event_at or now
        if isinstance(event, DeltaEvent):
            self.first_token_at = self.first_token_at or now
            self.parts.append(event.text)
        elif isinstance(event, StatusEvent) and event.stage != AnswerStage.WRITING:
            # The model turned to a tool: what it wrote before is not part of the reply.
            self.parts, self.first_token_at = [], None
        elif isinstance(event, ComparisonEvent):
            self.columns, self.rows = event, []
        elif isinstance(event, RowEvent):
            self.first_token_at = self.first_token_at or now
            self.rows.append(event)
        elif isinstance(event, PlacesEvent):
            self.first_token_at = self.first_token_at or now
            self.places = event
        elif isinstance(event, DoneEvent):
            self.done = event
        elif isinstance(event, ErrorEvent):
            self.error = event.message

    def fail(self, reason: str) -> None:
        self.error = reason

    @property
    def comparison(self) -> Comparison | None:
        if self.columns is None or not self.rows:
            return None
        return Comparison(cards=self.columns.cards, rows=self.rows)

    async def record(self) -> None:
        """Store the outcome once; later calls do nothing."""
        if self._recorded:
            return
        self._recorded = True
        done, comparison = self.done, self.comparison
        text = comparison_text(comparison) if comparison else "".join(self.parts)
        if self.places:
            text = places_text(self.places)
        near_user = self.places is not None and self.places.near_user
        timings: dict[str, Any] = {"total_ms": round((time.perf_counter() - self._started) * 1000)}
        if self.first_token_at:
            timings["first_text_ms"] = round(
                (self.first_token_at - self.asked_at).total_seconds() * 1000
            )
        values: dict[str, Any] = {
            "status": self.status,
            "answer": text,
            "comparison": comparison.model_dump(mode="json") if comparison else None,
            "first_event_at": self.first_event_at,
            "first_token_at": self.first_token_at,
            "completed_at": datetime.now(UTC),
            "error": self.error,
        }
        if done is not None and done.replacement is not None:
            # A guardrail replaced the reply: store what was shown, and keep the model's text.
            values |= {
                "answer": done.replacement,
                "model_answer": text or None,
                "comparison": None,
                "guardrail": done.guardrail,
            }
        if done is not None:
            timings["rag"] = done.timings.model_dump()
            timings["prompt_version"] = done.prompt_version
            if done.steps:
                timings["steps"] = [step.model_dump() for step in done.steps]
            values |= {
                "reply_type": done.reply_type,
                "options": done.options,
                "resolved_query": done.resolved_query,
                "cited_passage_ids": [] if near_user else done.cited_passage_ids,
                "answer_found": done.answer_found,
                "model": done.model,
                "input_tokens": done.usage.input_tokens if done.usage else None,
                "output_tokens": done.usage.output_tokens if done.usage else None,
            }
        values["timings"] = timings
        async with self.sessions() as session, session.begin():
            await session.execute(
                update(Message).where(Message.id == self.message_id).values(**values)
            )
        ANSWERS.labels(self.outcome).inc()
        ANSWER_SECONDS.observe(timings["total_ms"] / 1000)
        if "first_text_ms" in timings:
            FIRST_TEXT.observe(timings["first_text_ms"] / 1000)
        log.info(
            "answer recorded",
            extra={
                "fields": {
                    "trace_id": self.trace_id,
                    "conversation_id": str(self.conversation_id),
                    "message_id": str(self.message_id),
                    "status": self.status,
                    "answer_found": done.answer_found if done else None,
                    "model": done.model if done else None,
                    "guardrail": done.guardrail if done else None,
                    "reply_type": done.reply_type if done else None,
                    **{key: value for key, value in timings.items() if key not in ("rag", "steps")},
                }
            },
        )


async def relay(
    stream: AnswerStream, recorder: AnswerRecorder, opening: MessageEvent
) -> AsyncGenerator[bytes]:
    """SSE frames for the browser: the stored message's IDs, then the RAG events as they
    arrive. However the stream ends, the RAG stream is closed and the outcome recorded."""
    try:
        yield encode_event(opening)
        async for event in stream.events():
            recorder.observe(event)
            yield encode_event(event)
            if isinstance(event, DoneEvent | ErrorEvent):
                break
        if recorder.done is None and recorder.error is None:
            recorder.fail("The answer stream ended before the answer was complete.")
            yield encode_event(ErrorEvent(message=recorder.error or ""))
    except RagUnavailableError as exc:
        log.warning(
            "answer stream broke",
            extra={"fields": {"trace_id": recorder.trace_id, "error": str(exc)}},
        )
        recorder.fail("The answer service failed while answering.")
        yield encode_event(ErrorEvent(message=recorder.error or ""))
    finally:
        # Reached on completion, on failure, and when the browser leaves (cancellation or
        # GeneratorExit); shielded so the cleanup itself is not cancelled.
        with anyio.CancelScope(shield=True):
            await stream.aclose()
            await recorder.record()


async def fail_stale(sessions: async_sessionmaker[AsyncSession]) -> int:
    """Messages left `streaming` by a crash or restart can never finish; mark them failed.
    Only old ones: this or another instance may still be streaming the recent ones."""
    async with sessions() as session, session.begin():
        result = await session.execute(
            update(Message)
            .where(
                Message.status == "streaming",
                Message.asked_at < datetime.now(UTC) - STALE_AFTER,
            )
            .values(
                status="failed", error="The answer never finished; the service may have restarted."
            )
        )
    return int(getattr(result, "rowcount", 0) or 0)


async def sweep_stale(
    sessions: async_sessionmaker[AsyncSession], every: float = SWEEP_EVERY_SECONDS
) -> None:
    """Run `fail_stale` now and then every `every` seconds, until cancelled."""
    while True:
        try:
            await forget_old(sessions)
            stale = await fail_stale(sessions)
            if stale:
                log.warning(
                    "marked stale streaming messages failed", extra={"fields": {"count": stale}}
                )
        except Exception as exc:  # readiness reports the database; keep sweeping
            log.warning(
                "could not check for stale streaming messages",
                extra={"fields": {"error_type": type(exc).__name__}},
            )
        await asyncio.sleep(every)
