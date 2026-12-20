import asyncio
import time
from collections.abc import Awaitable, Callable
from enum import StrEnum

from abb_contracts.base import Contract


class CheckStatus(StrEnum):
    OK = "ok"
    FAIL = "fail"


class DependencyCheck(Contract):
    """Result of probing one dependency (database, extension, downstream service)."""

    name: str
    status: CheckStatus
    latency_ms: float
    detail: str | None = None


class ReadinessReport(Contract):
    """Returned by `/readyz`. `ready` is true only when every check passed."""

    service: str
    version: str
    ready: bool
    checks: list[DependencyCheck]

    @classmethod
    def from_checks(
        cls, service: str, version: str, checks: list[DependencyCheck]
    ) -> "ReadinessReport":
        return cls(
            service=service,
            version=version,
            ready=all(check.status is CheckStatus.OK for check in checks),
            checks=checks,
        )


async def run_check(
    name: str, probe: Callable[[], Awaitable[str | None]], timeout_seconds: float = 3.0
) -> DependencyCheck:
    """Run one readiness probe. A probe signals failure by raising; it may return a detail."""
    started = time.perf_counter()
    try:
        detail = await asyncio.wait_for(probe(), timeout_seconds)
        status = CheckStatus.OK
    except Exception as exc:
        detail = f"{type(exc).__name__}: {str(exc) or 'timed out'}"[:300]
        status = CheckStatus.FAIL
    elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
    return DependencyCheck(name=name, status=status, latency_ms=elapsed_ms, detail=detail)
