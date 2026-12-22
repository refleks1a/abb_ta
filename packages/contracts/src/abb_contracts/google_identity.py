"""How a service proves who it is to another one on Google Cloud.

On Cloud Run the RAG service is private: Google refuses any call without an identity token of
a service account that may call it. The token comes from the metadata server, which only code
running on Google Cloud can reach, so there is no key to store. Nothing here is used locally.
"""

import base64
import json
import time
from collections.abc import AsyncGenerator, Generator

import httpx

METADATA = "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default"
EARLY = 300  # seconds before a token ends at which a new one is fetched


class ServiceIdentity(httpx.Auth):
    """Adds this service's identity token to each request to the service at `audience`."""

    def __init__(self, audience: str, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._audience = audience.rstrip("/")
        self._transport = transport
        self._token = ""
        self._ends = 0.0

    async def async_auth_flow(
        self, request: httpx.Request
    ) -> AsyncGenerator[httpx.Request, httpx.Response]:
        if time.time() > self._ends - EARLY:
            query = {"audience": self._audience, "format": "full"}
            response = await _metadata("identity", query, self._transport)
            self._token = response.text.strip()
            self._ends = _expiry(self._token)
        request.headers["Authorization"] = f"Bearer {self._token}"
        yield request

    def sync_auth_flow(self, request: httpx.Request) -> Generator[httpx.Request, httpx.Response]:
        raise RuntimeError("ServiceIdentity works with httpx.AsyncClient only.")


async def access_token(transport: httpx.AsyncBaseTransport | None = None) -> str:
    """A token for Google's own APIs, with the rights of this service's account."""
    response = await _metadata("token", {}, transport)
    return str(response.json()["access_token"])


async def _metadata(
    what: str, query: dict[str, str], transport: httpx.AsyncBaseTransport | None
) -> httpx.Response:
    async with httpx.AsyncClient(transport=transport, timeout=5) as http:
        response = await http.get(
            f"{METADATA}/{what}", params=query, headers={"Metadata-Flavor": "Google"}
        )
        response.raise_for_status()
        return response


def _expiry(token: str) -> float:
    """When a token ends, read from the token itself. It is Google's to verify, not ours."""
    try:
        payload = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        return float(claims["exp"])
    except (IndexError, KeyError, ValueError, TypeError):
        return 0.0  # used once, then fetched again
