from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from abb_rag import __version__
from abb_rag.config import Settings, get_settings
from abb_rag.db import create_engine, create_sessionmaker
from abb_rag.migrate import head_revision
from abb_rag.routes import health, snapshots


def create_app(settings: Settings | None = None) -> FastAPI:
    """App factory. Run with `uvicorn abb_rag.main:create_app --factory`."""
    resolved = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_engine(resolved.database_url)
        app.state.settings = resolved
        app.state.engine = engine
        app.state.sessionmaker = create_sessionmaker(engine)
        app.state.head_revision = head_revision()
        yield
        await engine.dispose()

    app = FastAPI(title="ABB RAG service", version=__version__, lifespan=lifespan)
    app.include_router(health.router)
    app.include_router(snapshots.router, prefix="/v1")
    return app
