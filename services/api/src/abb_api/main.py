import asyncio
import contextlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from abb_api import __version__, logs, telemetry
from abb_api.chat import sweep_stale
from abb_api.config import Settings, get_settings
from abb_api.db import create_engine, create_sessionmaker
from abb_api.errors import handle_database_outages
from abb_api.headers import BrowserHeaders
from abb_api.identity import GoogleKeys, KeySource, TokenVerifier
from abb_api.migrate import head_revision
from abb_api.rag_client import RagClient, create_http_client
from abb_api.routes import accounts, analytics, chat, health, snapshots


def create_app(settings: Settings | None = None, keys: KeySource | None = None) -> FastAPI:
    """App factory. Run with `uvicorn abb_api.main:create_app --factory`. `keys` replaces
    Google's token-signing keys in tests."""
    resolved = settings or get_settings()
    logs.configure("abb_api", "api")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        telemetry.serve_metrics(resolved.metrics_port)
        engine = create_engine(resolved.database_url)
        http = create_http_client(
            resolved.rag_url, resolved.rag_timeout_seconds, identity=resolved.rag_identity
        )
        app.state.engine = engine
        app.state.sessionmaker = create_sessionmaker(engine)
        app.state.head_revision = head_revision()
        app.state.rag_client = RagClient(http)
        sweeper = asyncio.create_task(sweep_stale(app.state.sessionmaker))
        yield
        sweeper.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await sweeper
        await http.aclose()
        await engine.dispose()

    app = FastAPI(title="ABB Bank assistant API", version=__version__, lifespan=lifespan)
    app.state.settings = resolved
    app.state.token_verifier = (
        TokenVerifier(resolved.firebase_project_id, keys or GoogleKeys())
        if resolved.firebase_project_id
        else None
    )
    app.add_middleware(
        BrowserHeaders,
        auth_domain=resolved.firebase_auth_domain if resolved.accounts_enabled else None,
    )
    telemetry.instrument(app)
    handle_database_outages(app)
    app.include_router(health.router)
    app.include_router(snapshots.router, prefix="/api")
    app.include_router(accounts.router, prefix="/api")
    app.include_router(chat.router, prefix="/api")
    app.include_router(analytics.router, prefix="/api")

    # The built React app is served by this service in Docker and on Cloud Run; in
    # development, Vite serves it and proxies /api here.
    if resolved.static_dir and resolved.static_dir.is_dir():
        app.mount("/", StaticFiles(directory=resolved.static_dir, html=True), name="frontend")
    return app
