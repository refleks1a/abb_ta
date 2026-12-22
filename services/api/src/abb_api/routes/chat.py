"""Conversations and questions. Answers stream from the RAG service as server-sent events."""

import logging
from datetime import UTC, datetime
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from abb_api.chat import AnswerRecorder, recent_turns, relay, safety_identifier
from abb_api.db import SessionDep
from abb_api.identity import IdentityDep
from abb_api.limits import QuestionLimit
from abb_api.models import ClaimedGuest, Conversation, Message
from abb_api.rag_client import RagClientDep, RagRejectedError, RagUnavailableError
from abb_api.redaction import redact
from abb_api.routes.snapshots import forward
from abb_api.telemetry import current_trace_id
from abb_contracts.chat import (
    AnswerEvent,
    AnswerRequest,
    AskRequest,
    ConversationSummary,
    MessageEvent,
    NewConversation,
    SavedPassage,
)
from abb_contracts.snapshots import SnapshotStatus

log = logging.getLogger(__name__)

router = APIRouter(tags=["chat"])

MAX_TITLE = 200
SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
STREAM_DESCRIPTION = (
    "Server-sent events (text/event-stream): `message`, `status`, `sources`, `delta`… (or "
    "`comparison` and `row`… for a table), then `done` or `error`. "
    "Each `data` line is the JSON of the event's model."
)


async def _is_claimed(session: AsyncSession, owner: str) -> bool:
    query = select(ClaimedGuest.owner).where(ClaimedGuest.owner == owner)
    return (await session.scalars(query)).first() is not None


@router.post("/conversations", status_code=status.HTTP_201_CREATED)
async def create_conversation(
    body: NewConversation, session: SessionDep, rag: RagClientDep, identity: IdentityDep
) -> ConversationSummary:
    """Start a conversation pinned to a ready snapshot; every answer in it uses that one. It
    belongs to the caller: their account, or their guest ID."""
    if identity.owner is None and not identity.open:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Send a guest ID, or sign in.")
    if identity.owner is not None and await _is_claimed(session, identity.owner):
        raise HTTPException(
            status.HTTP_409_CONFLICT, "This guest's conversations have moved to an account."
        )
    snapshot = await forward(rag.get_snapshot(body.dataset_id))
    if snapshot.status == SnapshotStatus.RETIRED:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "This data has been replaced. Use the current data."
        )
    if snapshot.status != SnapshotStatus.READY:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Snapshot is {snapshot.status}.")
    conversation = Conversation(id=uuid4(), dataset_id=body.dataset_id, owner=identity.owner)
    session.add(conversation)
    await session.commit()
    await session.refresh(conversation)
    return ConversationSummary(
        conversation_id=conversation.id,
        dataset_id=conversation.dataset_id,
        created_at=conversation.created_at,
    )


@router.post(
    "/conversations/{conversation_id}/messages",
    response_class=StreamingResponse,
    responses={200: {"model": AnswerEvent, "description": STREAM_DESCRIPTION}},
)
async def ask(
    conversation_id: UUID,
    body: AskRequest,
    request: Request,
    session: SessionDep,
    rag: RagClientDep,
    identity: IdentityDep,
    _: QuestionLimit,
) -> StreamingResponse:
    """Ask a question. Card numbers and IBANs are removed from it first; it is then stored
    at once, the answer streams back, and its outcome (completed, interrupted or failed) is
    stored when the stream ends. The last turns of the conversation go with the question, so
    a follow-up is understood; `compare` compares the picked cards directly. A shared
    `location` is passed on for this one answer and never stored or logged."""
    conversation = await session.get(Conversation, conversation_id)
    if conversation is None or not identity.may_use(conversation):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such conversation.")
    question, redactions = redact(body.question)
    if conversation.title is None:
        conversation.title = question[:MAX_TITLE]
    history = await recent_turns(session, conversation.id)
    trace_id = current_trace_id() or uuid4().hex
    message = Message(
        id=uuid4(),
        conversation_id=conversation.id,
        interaction_type="comparison" if body.compare else "question",
        question=question,
        redactions=list(redactions),
        status="streaming",
        trace_id=trace_id,
        asked_at=datetime.now(UTC),
    )
    session.add(message)
    await session.commit()

    recorder = AnswerRecorder(
        request.app.state.sessionmaker, message.id, conversation.id, trace_id, message.asked_at
    )
    try:
        stream = await rag.answer(
            AnswerRequest(
                dataset_id=conversation.dataset_id,
                question=question,
                history=history,
                compare=body.compare,
                location=body.location,
                safety_identifier=safety_identifier(conversation),
            ),
            trace_id,
        )
    except RagRejectedError as exc:
        recorder.fail(exc.detail)
        await recorder.record()
        raise HTTPException(exc.status_code, exc.detail) from exc
    except RagUnavailableError as exc:
        log.warning(
            "RAG service unavailable", extra={"fields": {"trace_id": trace_id, "error": str(exc)}}
        )
        recorder.fail("The RAG service is unavailable.")
        await recorder.record()
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "The RAG service is unavailable.") from exc

    opening = MessageEvent(
        conversation_id=conversation.id,
        message_id=message.id,
        trace_id=trace_id,
        question=question,
        redactions=redactions,
    )
    return StreamingResponse(
        relay(stream, recorder, opening), media_type="text/event-stream", headers=SSE_HEADERS
    )


@router.get("/passages/{passage_id}")
async def get_passage(passage_id: UUID, rag: RagClientDep) -> SavedPassage:
    """A cited passage as saved in its snapshot: text, page title, section, collection date."""
    return await forward(rag.get_passage(passage_id))
