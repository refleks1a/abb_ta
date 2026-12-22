"""Service-to-service identity on Google Cloud, against a pretend metadata server."""

import base64
import json
import time

import httpx
import pytest

from abb_contracts.google_identity import ServiceIdentity, access_token


def _token(ends: float) -> str:
    claims = base64.urlsafe_b64encode(json.dumps({"exp": ends}).encode()).decode().rstrip("=")
    return f"header.{claims}.signature"


class Metadata:
    def __init__(self, *lifetimes: float) -> None:
        self.lifetimes = list(lifetimes)
        self.asked: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.asked.append(request)
        assert request.headers["metadata-flavor"] == "Google"
        if request.url.path.endswith("/token"):
            return httpx.Response(200, json={"access_token": "ya29.test"})
        return httpx.Response(200, text=_token(time.time() + self.lifetimes.pop(0)))


async def _calls(metadata: Metadata, count: int) -> list[str]:
    seen: list[str] = []

    def service(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers["authorization"])
        return httpx.Response(200)

    auth = ServiceIdentity("https://rag.example/", httpx.MockTransport(metadata))
    transport = httpx.MockTransport(service)
    async with httpx.AsyncClient(
        base_url="https://rag.example", transport=transport, auth=auth
    ) as http:
        for _ in range(count):
            await http.get("/v1/snapshots")
    return seen


async def test_one_token_serves_many_calls_and_names_the_service_it_is_for() -> None:
    metadata = Metadata(3600)
    seen = await _calls(metadata, 3)
    assert len(set(seen)) == 1
    assert seen[0].startswith("Bearer header.")
    [asked] = metadata.asked
    assert asked.url.params["audience"] == "https://rag.example"


async def test_a_token_about_to_end_is_replaced() -> None:
    metadata = Metadata(60, 3600)
    assert len(set(await _calls(metadata, 3))) == 2
    assert len(metadata.asked) == 2


async def test_without_a_token_the_call_fails_like_any_other() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    auth = ServiceIdentity("https://rag.example", httpx.MockTransport(down))
    async with httpx.AsyncClient(auth=auth) as http:
        with pytest.raises(httpx.HTTPError):
            await http.get("https://rag.example/")


async def test_access_token() -> None:
    assert await access_token(httpx.MockTransport(Metadata())) == "ya29.test"
