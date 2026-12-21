"""POST /v1/answer: stream a grounded answer as server-sent events."""

from collections.abc import AsyncIterator
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse

from abb_contracts.base import Contract
from abb_contracts.chat import AnswerEvent, AnswerRequest, encode_event
from abb_rag.answering import AnswerModel, answer_events
from abb_rag.db import SessionDep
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
    error. The snapshot is checked first, so a missing or unready one is a plain HTTP error."""
    await ready_dataset(session, body.dataset_id, embedder)
    trace_id = request.headers.get("x-trace-id") or uuid4().hex
    events = answer_events(
        request.app.state.sessionmaker,
        body.dataset_id,
        body.question,
        embedder,
        model,
        request.app.state.settings.answer_passages,
        trace_id,
        request.app.state.moderator,
        HybridConfig.of(request.app.state.settings),
        body.safety_identifier,
    )
    return StreamingResponse(_frames(events), media_type="text/event-stream", headers=SSE_HEADERS)


async def _frames(events: AsyncIterator[Contract]) -> AsyncIterator[bytes]:
    async for event in events:
        yield encode_event(event)
