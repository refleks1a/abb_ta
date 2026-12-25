"""An HTTP client that tries again when the site is busy or the connection breaks.

Every request of a crawl goes through it: the sitemap, `robots.txt`, runtime sources, pages
and PDFs. One 503 on the list of ATMs would otherwise cost every ATM in the export.
"""

import asyncio
from typing import Any

import httpx

RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
MAX_WAIT_SECONDS = 30.0


class PatientClient(httpx.AsyncClient):
    """Up to `attempts` tries, waiting twice as long each time. The last answer is returned
    whatever its status; a refusal such as 403 is returned at once, never repeated."""

    def __init__(self, *, attempts: int, wait_seconds: float, **options: Any) -> None:
        super().__init__(**options)
        self._attempts = max(1, attempts)
        self._wait_seconds = wait_seconds

    async def send(self, request: httpx.Request, **options: Any) -> httpx.Response:
        for attempt in range(self._attempts - 1):
            try:
                response = await super().send(request, **options)
            except httpx.TransportError:
                pass
            else:
                if response.status_code not in RETRY_STATUSES:
                    return response
                await response.aclose()
            await asyncio.sleep(min(self._wait_seconds * 2**attempt, MAX_WAIT_SECONDS))
        return await super().send(request, **options)
