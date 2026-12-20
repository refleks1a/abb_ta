from fastapi import APIRouter, Request, Response, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from abb_contracts.health import ReadinessReport, run_check
from abb_rag import SERVICE_NAME, __version__

router = APIRouter(tags=["health"])


@router.get("/healthz")
async def liveness() -> dict[str, str]:
    """The process is up. No dependencies are checked, so restarts are not triggered by them."""
    return {"status": "ok"}


@router.get("/readyz")
async def readiness(request: Request, response: Response) -> ReadinessReport:
    """Database reachable, pgvector installed, and schema migrated to the code's head revision."""
    engine: AsyncEngine = request.app.state.engine
    expected_revision: str | None = request.app.state.head_revision

    async def database() -> str | None:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
        return None

    async def pgvector() -> str | None:
        async with engine.connect() as connection:
            version = await connection.scalar(
                text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
            )
        if version is None:
            raise RuntimeError("extension 'vector' is not installed")
        return f"pgvector {version}"

    async def migrations() -> str | None:
        async with engine.connect() as connection:
            current = await connection.scalar(text("SELECT version_num FROM rag.alembic_version"))
        if current != expected_revision:
            raise RuntimeError(f"schema at {current}, code expects {expected_revision}")
        return f"revision {current}"

    report = ReadinessReport.from_checks(
        SERVICE_NAME,
        __version__,
        [
            await run_check("database", database),
            await run_check("pgvector", pgvector),
            await run_check("migrations", migrations),
        ],
    )
    if not report.ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return report
