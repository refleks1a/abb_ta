"""Passage search over one snapshot (hybrid, or dense for comparison), and saved passages."""

from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, status

from abb_contracts.chat import SavedPassage
from abb_contracts.snapshots import SearchHit, SearchMode, SearchRequest, SearchResponse
from abb_rag.db import SessionDep
from abb_rag.embeddings import EmbeddingError
from abb_rag.guardrails import language_of
from abb_rag.retrieval import HybridConfig, hybrid, nearest, ready_dataset, saved_passage
from abb_rag.routes.snapshots import EmbedderDep, default_dataset

router = APIRouter(tags=["search"])


@router.post("/search")
async def search(
    body: SearchRequest, session: SessionDep, embedder: EmbedderDep, request: Request
) -> SearchResponse:
    default = None if body.dataset_id else await default_dataset(session)
    dataset_id = body.dataset_id or (default.id if default else None)
    if dataset_id is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No ready snapshot to search.")
    dataset = await ready_dataset(session, dataset_id, embedder)
    try:
        [vector] = await embedder.embed([body.query])
    except EmbeddingError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc

    if body.mode == SearchMode.DENSE:
        sources = await nearest(session, dataset.id, vector, body.limit)
    else:
        config = HybridConfig.of(request.app.state.settings)
        language = language_of(body.query)
        sources = await hybrid(
            session, dataset.id, body.query, vector, body.limit, language, config
        )
    hits = [
        SearchHit(
            passage_id=source.passage_id,
            score=source.score,
            passage_type=source.passage_type,
            heading_path=source.heading_path,
            text=source.text,
            page_url=source.page_url,
            page_title=source.page_title,
            language=source.language,
            collected_at=source.collected_at,
        )
        for source in sources
    ]
    return SearchResponse(
        dataset_id=dataset.id,
        query=body.query,
        mode=body.mode,
        embedding_model=embedder.model,
        hits=hits,
    )


@router.get("/passages/{passage_id}")
async def get_passage(passage_id: UUID, session: SessionDep) -> SavedPassage:
    """A passage as saved in its snapshot, for a citation in any conversation."""
    passage = await saved_passage(session, passage_id)
    if passage is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such passage.")
    return passage
