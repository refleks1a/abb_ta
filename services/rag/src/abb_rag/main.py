import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from abb_rag import __version__, logs, telemetry
from abb_rag.answer_model import AnswerModel, OpenAIAnswerModel
from abb_rag.config import Settings, get_settings
from abb_rag.db import create_engine, create_sessionmaker
from abb_rag.embeddings import Embedder, OpenAIEmbedder
from abb_rag.errors import handle_database_outages
from abb_rag.guardrails import Moderator, OpenAIModerator
from abb_rag.ingestion import Indexer, fail_interrupted
from abb_rag.migrate import head_revision
from abb_rag.routes import answer, health, refresh, search, snapshots

log = logging.getLogger(__name__)


def create_app(
    settings: Settings | None = None,
    embedder: Embedder | None = None,
    answer_model: AnswerModel | None = None,
    moderator: Moderator | None = None,
) -> FastAPI:
    """App factory. Run with `uvicorn abb_rag.main:create_app --factory`.

    Without an injected `embedder`, `answer_model` and `moderator`, OpenAI is used when
    OPENAI_API_KEY is set; without a key, the service still lists snapshots but cannot index,
    search or answer, and questions are not screened.
    """
    resolved = settings or get_settings()
    logs.configure("abb_rag", "rag")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_engine(resolved.database_url)
        sessions = create_sessionmaker(engine)
        telemetry.serve_metrics(resolved.metrics_port)
        app.state.settings = resolved
        app.state.engine = engine
        app.state.sessionmaker = sessions
        app.state.head_revision = head_revision()
        backend = embedder or _openai_embedder(resolved)
        app.state.indexer = Indexer(sessions, backend, resolved.keep_snapshots) if backend else None
        # Questions have a token budget of their own: they must not wait behind the indexing.
        app.state.question_embedder = embedder or _openai_embedder(resolved)
        app.state.answer_model = answer_model or _openai_answer_model(resolved)
        app.state.moderator = moderator or _openai_moderator(resolved)
        try:
            interrupted = await fail_interrupted(sessions)
            if interrupted:
                log.warning("marked %d interrupted snapshot(s) failed", interrupted)
        except Exception:  # readiness reports the database; startup must not crash on it
            log.exception("could not check for interrupted snapshots")
        yield
        if app.state.indexer:
            await app.state.indexer.close()
        await engine.dispose()

    app = FastAPI(title="ABB RAG service", version=__version__, lifespan=lifespan)
    telemetry.instrument(app)
    handle_database_outages(app)
    app.include_router(health.router)
    app.include_router(snapshots.router, prefix="/v1")
    app.include_router(search.router, prefix="/v1")
    app.include_router(refresh.router, prefix="/v1")
    app.include_router(answer.router, prefix="/v1")
    return app


def _openai_embedder(settings: Settings) -> Embedder | None:
    if settings.openai_api_key is None or not settings.openai_api_key.get_secret_value():
        log.warning("OPENAI_API_KEY is not set: indexing and search are disabled")
        return None
    return OpenAIEmbedder(
        settings.openai_api_key.get_secret_value(),
        settings.embedding_model,
        settings.embedding_dimensions,
        settings.embedding_tokens_per_minute,
    )


def _openai_moderator(settings: Settings) -> Moderator | None:
    key = settings.openai_api_key.get_secret_value() if settings.openai_api_key else ""
    if not key or not settings.moderation_model:
        return None
    return OpenAIModerator(key, settings.moderation_model)


def _openai_answer_model(settings: Settings) -> AnswerModel | None:
    if settings.openai_api_key is None or not settings.openai_api_key.get_secret_value():
        return None
    return OpenAIAnswerModel(
        settings.openai_api_key.get_secret_value(),
        settings.answer_model,
        settings.answer_max_output_tokens,
        settings.answer_reasoning_effort or None,
    )
