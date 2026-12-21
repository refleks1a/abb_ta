"""Typed HTTP client for the RAG service. Every response is parsed into a shared contract."""

from typing import Annotated, Any
from uuid import UUID

import httpx
from fastapi import Depends, Request
from pydantic import BaseModel, ValidationError

from abb_contracts.health import ReadinessReport
from abb_contracts.snapshots import SearchRequest, SearchResponse, SnapshotList, SnapshotSummary

UPLOAD_TIMEOUT_SECONDS = 120.0  # validating a 20 MiB export takes a few seconds


class RagUnavailableError(Exception):
    """The RAG service could not be reached or answered with an unusable response."""


class RagRejectedError(Exception):
    """The RAG service refused the request (4xx); its reason is safe to show the user."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


class RagClient:
    def __init__(self, http: httpx.AsyncClient) -> None:
        self._http = http

    async def readiness(self) -> ReadinessReport:
        # /readyz answers 503 with a valid report when a dependency is down; keep the report.
        return await self._send("GET", "/readyz", ReadinessReport, accept={200, 503})

    async def list_snapshots(self) -> SnapshotList:
        return await self._send("GET", "/v1/snapshots", SnapshotList)

    async def get_snapshot(self, dataset_id: UUID) -> SnapshotSummary:
        return await self._send("GET", f"/v1/snapshots/{dataset_id}", SnapshotSummary)

    async def upload(
        self, body: bytes, content_encoding: str | None
    ) -> tuple[int, SnapshotSummary]:
        """Forward an export as received (gzip stays gzip). Returns 202 for a new snapshot,
        200 when the same file is already indexed or indexing."""
        headers = {"Content-Type": "application/json"}
        if content_encoding:
            headers["Content-Encoding"] = content_encoding
        response = await self._request(
            "POST",
            "/v1/snapshots",
            content=body,
            headers=headers,
            timeout=httpx.Timeout(UPLOAD_TIMEOUT_SECONDS),
        )
        return response.status_code, self._parse(
            response, "POST /v1/snapshots", SnapshotSummary, {200, 202}
        )

    async def search(self, request: SearchRequest) -> SearchResponse:
        return await self._send(
            "POST", "/v1/search", SearchResponse, json=request.model_dump(mode="json")
        )

    async def _send[T: BaseModel](
        self,
        method: str,
        path: str,
        model: type[T],
        accept: set[int] | None = None,
        **kwargs: Any,
    ) -> T:
        response = await self._request(method, path, **kwargs)
        return self._parse(response, f"{method} {path}", model, accept or {200})

    async def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        try:
            return await self._http.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise RagUnavailableError(f"{method} {path}: {type(exc).__name__}: {exc}") from exc

    @staticmethod
    def _parse[T: BaseModel](
        response: httpx.Response, label: str, model: type[T], accept: set[int]
    ) -> T:
        if response.status_code not in accept:
            code, detail = response.status_code, _detail(response)
            # A refusal, or a stated reason the service cannot do it now (no OpenAI key, quota
            # exhausted): the browser should see the reason. A bare 5xx is an outage.
            if 400 <= code < 500 or (code in {502, 503} and detail is not None):
                raise RagRejectedError(code, detail or f"HTTP {code}")
            raise RagUnavailableError(f"{label}: HTTP {code}")
        try:
            return model.model_validate_json(response.content)
        except ValidationError as exc:
            raise RagUnavailableError(f"{label}: response violates contract: {exc}") from exc


def _detail(response: httpx.Response) -> str | None:
    """FastAPI's `detail` message, when the response carries one."""
    try:
        body = response.json()
    except ValueError:
        return None
    detail = body.get("detail") if isinstance(body, dict) else None
    return detail if isinstance(detail, str) else None


def create_http_client(base_url: str, timeout_seconds: float) -> httpx.AsyncClient:
    return httpx.AsyncClient(base_url=base_url, timeout=httpx.Timeout(timeout_seconds))


def get_rag_client(request: Request) -> RagClient:
    client: RagClient = request.app.state.rag_client
    return client


RagClientDep = Annotated[RagClient, Depends(get_rag_client)]
