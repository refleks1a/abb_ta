"""POST /v1/answer: stream a grounded answer as server-sent events."""

from collections.abc import AsyncGenerator
from contextlib import aclosing
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse

from abb_contracts.base import Contract
from abb_contracts.chat import AnswerEvent, AnswerRequest, DoneEvent, encode_event
from abb_rag.answer_model import AnswerModel
from abb_rag.answering import AnswerService, answer_events
from abb_rag.cards import load_catalog
from abb_rag.config import Settings
from abb_rag.db import SessionDep
from abb_rag.places import has_points
from abb_rag.retention import mark_cited
from abb_rag.retrieval import HybridConfig, ready_dataset
from abb_rag.routes.snapshots import EmbedderDep

router = APIRouter(tags=["answer"])

SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


def get_answer_model(request: Request) -> AnswerModel:
    model: AnswerModel | None = request.app.state.answer_model
    if model is None:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "Answering is unavailable: OPENAI_API_KEY is not set for the RAG service.",
        )
    return model


AnswerModelDep = Annotated[AnswerModel, Depends(get_answer_model)]


@router.post(
    "/answer",
    response_class=StreamingResponse,
    responses={
        200: {"model": AnswerEvent, "description": "Server-sent events (text/event-stream)"}
    },
)
async def answer(
    body: AnswerRequest,
    request: Request,
    session: SessionDep,
    embedder: EmbedderDep,
    model: AnswerModelDep,
) -> StreamingResponse:
    """Retrieve from the snapshot and stream the answer: status, sources, text, then done or
    error. The snapshot and any cards to compare are checked first, so an unknown one is a
    plain HTTP error."""
    await ready_dataset(session, body.dataset_id, embedder)
    cards = await load_catalog(session, body.dataset_id)
    unknown = [card_id for card_id in body.compare or [] if cards.by_id(card_id) is None]
    if unknown:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"This snapshot has no such card: {', '.join(unknown)[:200]}",
        )
    if body.compare and len(set(body.compare)) < len(body.compare):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Choose different cards to compare."
        )
    located = await has_points(session, body.dataset_id)
    # Give the connection back now: this session would otherwise stay open while the answer
    # streams, and ten simultaneous answers would use up the pool.
    await session.close()
    settings: Settings = request.app.state.settings
    service = AnswerService(
        sessions=request.app.state.sessionmaker,
        embedder=embedder,
        model=model,
        moderator=request.app.state.moderator,
        passages=settings.answer_passages,
        followup_passages=settings.answer_followup_passages,
        search=HybridConfig.of(settings),
    )
    trace_id = request.headers.get("x-trace-id") or uuid4().hex
    events = answer_events(service, body, cards, trace_id, located)
    return StreamingResponse(
        _frames(events, service), media_type="text/event-stream", headers=SSE_HEADERS
    )


async def _frames(
    events: AsyncGenerator[Contract], service: AnswerService
) -> AsyncGenerator[bytes]:
    async with aclosing(events):  # when the client leaves, stop the model at once
        async for event in events:
            if isinstance(event, DoneEvent):  # before it is sent: the reader leaves after it
                await mark_cited(service.sessions, event.cited_passage_ids)
            yield encode_event(event)
