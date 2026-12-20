from fastapi import APIRouter, Request, Response, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from abb_api import SERVICE_NAME, __version__
from abb_api.rag_client import RagClientDep
from abb_contracts.health import CheckStatus, ReadinessReport, run_check

router = APIRouter(tags=["health"])


@router.get("/healthz")
async def liveness() -> dict[str, str]:
    """The process is up. No dependencies are checked, so restarts are not triggered by them."""
    return {"status": "ok"}


@router.get("/readyz")
async def readiness(request: Request, response: Response, rag: RagClientDep) -> ReadinessReport:
    """Database reachable, schema at the code's head revision, and the RAG service ready."""
    engine: AsyncEngine = request.app.state.engine
    expected_revision: str | None = request.app.state.head_revision

    async def database() -> str | None:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
        return None

    async def migrations() -> str | None:
        async with engine.connect() as connection:
            current = await connection.scalar(text("SELECT version_num FROM app.alembic_version"))
        if current != expected_revision:
            raise RuntimeError(f"schema at {current}, code expects {expected_revision}")
        return f"revision {current}"

    async def rag_service() -> str | None:
        report = await rag.readiness()
        failed = [check.name for check in report.checks if check.status is not CheckStatus.OK]
        if not report.ready:
            raise RuntimeError(f"rag not ready: {', '.join(failed)}")
        return f"rag {report.version}"

    report = ReadinessReport.from_checks(
        SERVICE_NAME,
        __version__,
        [
            await run_check("database", database),
            await run_check("migrations", migrations),
            await run_check("rag", rag_service),
        ],
    )
    if not report.ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return report
