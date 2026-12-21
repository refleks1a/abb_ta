import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from abb_api import __version__, logs
from abb_api.chat import fail_stale
from abb_api.config import Settings, get_settings
from abb_api.db import create_engine, create_sessionmaker
from abb_api.migrate import head_revision
from abb_api.rag_client import RagClient, create_http_client
from abb_api.routes import analytics, chat, health, snapshots

log = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    """App factory. Run with `uvicorn abb_api.main:create_app --factory`."""
    resolved = settings or get_settings()
    logs.configure("abb_api", "api")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_engine(resolved.database_url)
        http = create_http_client(resolved.rag_url, resolved.rag_timeout_seconds)
        app.state.settings = resolved
        app.state.engine = engine
        app.state.sessionmaker = create_sessionmaker(engine)
        app.state.head_revision = head_revision()
        app.state.rag_client = RagClient(http)
        try:
            stale = await fail_stale(app.state.sessionmaker)
            if stale:
                log.warning("marked %d stale streaming message(s) failed", stale)
        except Exception:  # readiness reports the database; startup must not crash on it
            log.exception("could not check for stale streaming messages")
        yield
        await http.aclose()
        await engine.dispose()

    app = FastAPI(title="ABB Bank assistant API", version=__version__, lifespan=lifespan)
    app.include_router(health.router)
    app.include_router(snapshots.router, prefix="/api")
    app.include_router(chat.router, prefix="/api")
    app.include_router(analytics.router, prefix="/api")

    # The built React app is served by this service in Docker and on Cloud Run; in
    # development, Vite serves it and proxies /api here.
    if resolved.static_dir and resolved.static_dir.is_dir():
        app.mount("/", StaticFiles(directory=resolved.static_dir, html=True), name="frontend")
    return app
