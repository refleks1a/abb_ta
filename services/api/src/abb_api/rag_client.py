"""Typed HTTP client for the RAG service. Every response is parsed into a shared contract."""

from typing import Annotated

import httpx
from fastapi import Depends, Request
from pydantic import BaseModel, ValidationError

from abb_contracts.health import ReadinessReport
from abb_contracts.snapshots import SnapshotList


class RagUnavailableError(Exception):
    """The RAG service could not be reached or answered with an unusable response."""


class RagClient:
    def __init__(self, http: httpx.AsyncClient) -> None:
        self._http = http

    async def readiness(self) -> ReadinessReport:
        # /readyz answers 503 with a valid report when a dependency is down; keep the report.
        return await self._get("/readyz", ReadinessReport, accept_statuses={200, 503})

    async def list_snapshots(self) -> SnapshotList:
        return await self._get("/v1/snapshots", SnapshotList)

    async def _get[T: BaseModel](
        self, path: str, model: type[T], accept_statuses: set[int] | None = None
    ) -> T:
        accepted = accept_statuses or {200}
        try:
            response = await self._http.get(path)
        except httpx.HTTPError as exc:
            raise RagUnavailableError(f"GET {path}: {type(exc).__name__}: {exc}") from exc
        if response.status_code not in accepted:
            raise RagUnavailableError(f"GET {path}: HTTP {response.status_code}")
        try:
            return model.model_validate_json(response.content)
        except ValidationError as exc:
            raise RagUnavailableError(f"GET {path}: response violates contract: {exc}") from exc


def create_http_client(base_url: str, timeout_seconds: float) -> httpx.AsyncClient:
    return httpx.AsyncClient(base_url=base_url, timeout=httpx.Timeout(timeout_seconds))


def get_rag_client(request: Request) -> RagClient:
    client: RagClient = request.app.state.rag_client
    return client


RagClientDep = Annotated[RagClient, Depends(get_rag_client)]
