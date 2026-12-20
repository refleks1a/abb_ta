from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from abb_api import __version__
from abb_api.config import Settings, get_settings
from abb_api.db import create_engine, create_sessionmaker
from abb_api.migrate import head_revision
from abb_api.rag_client import RagClient, create_http_client
from abb_api.routes import health, snapshots


def create_app(settings: Settings | None = None) -> FastAPI:
    """App factory. Run with `uvicorn abb_api.main:create_app --factory`."""
    resolved = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_engine(resolved.database_url)
        http = create_http_client(resolved.rag_url, resolved.rag_timeout_seconds)
        app.state.settings = resolved
        app.state.engine = engine
        app.state.sessionmaker = create_sessionmaker(engine)
        app.state.head_revision = head_revision()
        app.state.rag_client = RagClient(http)
        yield
        await http.aclose()
        await engine.dispose()

    app = FastAPI(title="ABB Bank assistant API", version=__version__, lifespan=lifespan)
    app.include_router(health.router)
    app.include_router(snapshots.router, prefix="/api")

    # The built React app is served by this service in Docker and on Cloud Run; in
    # development, Vite serves it and proxies /api here.
    if resolved.static_dir and resolved.static_dir.is_dir():
        app.mount("/", StaticFiles(directory=resolved.static_dir, html=True), name="frontend")
    return app
