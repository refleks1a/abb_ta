"""Typed HTTP client for the RAG service. Every response is parsed into a shared contract."""

from collections.abc import AsyncIterator
from typing import Annotated, Any, NoReturn
from uuid import UUID

import httpx
from fastapi import Depends, Request
from pydantic import BaseModel, ValidationError

from abb_contracts.base import Contract
from abb_contracts.chat import AnswerRequest, SavedPassage, decode_event
from abb_contracts.google_identity import ServiceIdentity
from abb_contracts.health import ReadinessReport
from abb_contracts.refresh import RefreshJob, RefreshStatus
from abb_contracts.snapshots import (
    CardList,
    SearchRequest,
    SearchResponse,
    SnapshotList,
    SnapshotSummary,
)

UPLOAD_TIMEOUT_SECONDS = 120.0  # validating a 20 MiB export takes a few seconds
ANSWER_READ_TIMEOUT_SECONDS = 60.0  # longest silence between two events of an answer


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

    async def start_refresh(self) -> tuple[int, RefreshJob]:
        """202 for a new refresh, 200 for the one already running."""
        response = await self._request("POST", "/v1/refresh")
        return response.status_code, self._parse(
            response, "POST /v1/refresh", RefreshJob, {200, 202}
        )

    async def refresh_status(self) -> RefreshStatus:
        return await self._send("GET", "/v1/refresh", RefreshStatus)

    async def export(self, dataset_id: UUID) -> bytes:
        """A snapshot's export, still gzipped."""
        path = f"/v1/snapshots/{dataset_id}/export"
        timeout = httpx.Timeout(UPLOAD_TIMEOUT_SECONDS)
        try:
            async with self._http.stream("GET", path, timeout=timeout) as response:
                if response.status_code != 200:
                    await response.aread()
                    self._raise_for(response, f"GET {path}")
                return b"".join([part async for part in response.aiter_raw()])
        except httpx.HTTPError as exc:
            raise RagUnavailableError(f"GET {path}: {type(exc).__name__}: {exc}") from exc

    async def list_cards(self, dataset_id: UUID, language: str) -> CardList:
        path = f"/v1/snapshots/{dataset_id}/cards"
        return await self._send("GET", path, CardList, params={"language": language})

    async def upload(
        self, body: bytes, content_encoding: str | None, reuse_only: bool = False
    ) -> tuple[int, SnapshotSummary]:
        """Forward an export as received (gzip stays gzip). Returns 202 for a new snapshot,
        200 when the same file is already indexed or indexing. With `reuse_only`, any other
        file is refused."""
        headers = {"Content-Type": "application/json"}
        if content_encoding:
            headers["Content-Encoding"] = content_encoding
        response = await self._request(
            "POST",
            "/v1/snapshots",
            content=body,
            params={"reuse_only": "true"} if reuse_only else None,
            headers=headers,
            timeout=httpx.Timeout(UPLOAD_TIMEOUT_SECONDS),
        )
        return response.status_code, self._parse(
            response, "POST /v1/snapshots", SnapshotSummary, {200, 202}
        )

    async def get_passage(self, passage_id: UUID) -> SavedPassage:
        return await self._send("GET", f"/v1/passages/{passage_id}", SavedPassage)

    async def answer(self, request: AnswerRequest, trace_id: str) -> "AnswerStream":
        """Open the answer stream. A refusal before streaming (unknown or unready snapshot,
        no OpenAI key) raises like any other call; events are read from the result."""
        outgoing = self._http.build_request(
            "POST",
            "/v1/answer",
            json=request.model_dump(mode="json"),
            headers={"X-Trace-Id": trace_id, "Accept": "text/event-stream"},
            timeout=httpx.Timeout(self._http.timeout.connect, read=ANSWER_READ_TIMEOUT_SECONDS),
        )
        try:
            response = await self._http.send(outgoing, stream=True)
        except httpx.HTTPError as exc:
            raise RagUnavailableError(f"POST /v1/answer: {type(exc).__name__}: {exc}") from exc
        if response.status_code != 200:
            await response.aread()
            await response.aclose()
            self._raise_for(response, "POST /v1/answer")
        return AnswerStream(response)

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
    def _raise_for(response: httpx.Response, label: str) -> NoReturn:
        code, detail = response.status_code, _detail(response)
        # A refusal, or a stated reason the service cannot do it now (no OpenAI key, quota
        # exhausted): the browser should see the reason. A bare 5xx is an outage.
        if 400 <= code < 500 or (code in {502, 503} and detail is not None):
            raise RagRejectedError(code, detail or f"HTTP {code}")
        raise RagUnavailableError(f"{label}: HTTP {code}")

    @staticmethod
    def _parse[T: BaseModel](
        response: httpx.Response, label: str, model: type[T], accept: set[int]
    ) -> T:
        if response.status_code not in accept:
            RagClient._raise_for(response, label)
        try:
            return model.model_validate_json(response.content)
        except ValidationError as exc:
            raise RagUnavailableError(f"{label}: response violates contract: {exc}") from exc


class AnswerStream:
    """Events of one answer as contract models, read from the RAG service's SSE stream."""

    def __init__(self, response: httpx.Response) -> None:
        self._response = response

    async def events(self) -> AsyncIterator[Contract]:
        name, data = "", []
        try:
            async for line in self._response.aiter_lines():
                if line.startswith("event:"):
                    name = line.removeprefix("event:").strip()
                elif line.startswith("data:"):
                    data.append(line.removeprefix("data:").strip())
                elif not line and name:
                    yield decode_event(name, "\n".join(data))
                    name, data = "", []
        except httpx.HTTPError as exc:
            raise RagUnavailableError(f"answer stream: {type(exc).__name__}: {exc}") from exc
        except (KeyError, ValidationError) as exc:
            raise RagUnavailableError(f"answer stream violates contract: {exc}") from exc

    async def aclose(self) -> None:
        """Closing the stream tells the RAG service the client left, which stops the model."""
        await self._response.aclose()


def _detail(response: httpx.Response) -> str | None:
    """FastAPI's `detail` message, when the response carries one."""
    try:
        body = response.json()
    except ValueError:
        return None
    detail = body.get("detail") if isinstance(body, dict) else None
    return detail if isinstance(detail, str) else None


# Idle connections are dropped before the RAG server's keep-alive (30 s, set in its
# Dockerfile) closes them. With both at uvicorn's and httpx's default of 5 s, a request
# could go out on a connection the server was closing, and fail with a 502.
KEEPALIVE_SECONDS = 20.0


def create_http_client(
    base_url: str, timeout_seconds: float, *, identity: bool = False
) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url=base_url,
        auth=ServiceIdentity(base_url) if identity else None,
        timeout=httpx.Timeout(timeout_seconds),
        limits=httpx.Limits(keepalive_expiry=KEEPALIVE_SECONDS),
    )


def get_rag_client(request: Request) -> RagClient:
    client: RagClient = request.app.state.rag_client
    return client


RagClientDep = Annotated[RagClient, Depends(get_rag_client)]
