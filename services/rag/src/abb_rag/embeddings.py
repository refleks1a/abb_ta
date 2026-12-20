"""Embedding backends and the key that lets a vector be reused.

A vector depends only on its input text, the model, and the dimensions, so `embedding_key`
hashes those three. Re-indexing a refreshed export embeds only passages whose key is new;
unchanged passages reuse the vectors already stored (ARCHITECTURE.md, "Reuse embeddings").
"""

import asyncio
import hashlib
import logging
import math
import re
import time
from collections import deque
from collections.abc import Callable, Sequence
from typing import Protocol

import openai
from openai import AsyncOpenAI

BATCH_SIZE = 256  # inputs per request; ~500 tokens each stays far below the request limit
CONCURRENCY = 4
CHARS_PER_TOKEN = 3  # Azerbaijani and Russian; English needs fewer tokens, so this is safe
RATE_LIMIT_RETRIES = 8
_WORD = re.compile(r"\w+")
_DURATION = re.compile(r"(?:(\d+)m)?(?:([\d.]+)s)?(?:(\d+)ms)?$")
log = logging.getLogger(__name__)


class EmbeddingError(Exception):
    """The embedding backend failed; the message is safe to show (it holds no secrets)."""


class Embedder(Protocol):
    model: str
    dimensions: int

    async def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


def embedding_key(model: str, dimensions: int, text: str) -> str:
    return hashlib.sha256(f"{model}\n{dimensions}\n{text}".encode()).hexdigest()


class TokenBudget:
    """Tokens sent in the last minute, shared by concurrent requests. A request waits until
    it fits under the account's tokens-per-minute limit instead of being refused (429)."""

    def __init__(self, per_minute: int) -> None:
        self.per_minute = per_minute
        self._sent: deque[list[float]] = deque()  # [sent_at, tokens]
        self._lock = asyncio.Lock()

    async def acquire(self, tokens: int) -> list[float]:
        async with self._lock:
            while True:
                now = time.monotonic()
                while self._sent and now - self._sent[0][0] >= 60:
                    self._sent.popleft()
                used = sum(entry[1] for entry in self._sent)
                if not self._sent or used + tokens <= self.per_minute:
                    entry = [now, float(tokens)]
                    self._sent.append(entry)
                    return entry
                await asyncio.sleep(60.05 - (now - self._sent[0][0]))

    @staticmethod
    def settle(entry: list[float], actual_tokens: int) -> None:
        """Replace the estimate with the usage the API reported."""
        entry[1] = float(actual_tokens)


class OpenAIEmbedder:
    def __init__(
        self, api_key: str, model: str, dimensions: int, tokens_per_minute: int = 900_000
    ) -> None:
        self.model = model
        self.dimensions = dimensions
        self._budget = TokenBudget(tokens_per_minute)
        # Short SDK retries cover transient errors; rate limits are waited out below.
        self._client = AsyncOpenAI(api_key=api_key, max_retries=2, timeout=120)

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        estimate = sum(len(text) // CHARS_PER_TOKEN + 1 for text in texts)
        for attempt in range(1, RATE_LIMIT_RETRIES + 1):
            entry = await self._budget.acquire(estimate)
            try:
                response = await self._client.embeddings.create(
                    model=self.model, input=list(texts), dimensions=self.dimensions
                )
            except openai.RateLimitError as exc:
                if getattr(exc, "code", None) == "insufficient_quota":
                    raise EmbeddingError(
                        "OpenAI quota is exhausted: check the account's billing."
                    ) from exc
                wait = _reset_seconds(exc.response.headers) or 15.0 * attempt
                log.warning("embedding rate limited; retrying in %.1f s", wait)
                await asyncio.sleep(wait)
                continue
            except openai.OpenAIError as exc:
                code = getattr(exc, "code", None)
                raise EmbeddingError(
                    f"OpenAI embeddings failed: {type(exc).__name__}"
                    + (f" ({code})" if code else "")
                ) from exc
            self._budget.settle(entry, response.usage.total_tokens)
            ordered = sorted(response.data, key=lambda item: item.index)
            return [item.embedding for item in ordered]
        raise EmbeddingError("OpenAI embeddings stayed rate limited; try again later.")


def _reset_seconds(headers: object) -> float | None:
    """`x-ratelimit-reset-tokens` ("30.7s", "1m2s", "250ms") or `retry-after`, in seconds."""
    get = getattr(headers, "get", None)
    if get is None:
        return None
    for name in ("x-ratelimit-reset-tokens", "retry-after"):
        value = get(name)
        if not value:
            continue
        try:
            return float(value) + 0.5
        except ValueError:
            match = _DURATION.match(value.strip())
            if match and any(match.groups()):
                minutes, seconds, millis = match.groups()
                total = int(minutes or 0) * 60 + float(seconds or 0) + int(millis or 0) / 1000
                return total + 0.5
    return None


class HashEmbedder:
    """A deterministic stand-in for tests: a bag of hashed words, normalized. Texts that
    share words score higher, which is enough to test retrieval without the network."""

    model = "test-hash-embedding"

    def __init__(self, dimensions: int) -> None:
        self.dimensions = dimensions

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._vector(text) for text in texts]

    def _vector(self, text: str) -> list[float]:
        vector = [0.0] * self.dimensions
        for word in _WORD.findall(text.lower()):
            digest = hashlib.blake2b(word.encode(), digest_size=8).digest()
            vector[int.from_bytes(digest) % self.dimensions] += 1.0
        norm = math.sqrt(sum(v * v for v in vector)) or 1.0
        return [v / norm for v in vector]


async def embed_all(
    embedder: Embedder,
    texts: Sequence[str],
    on_batch: Callable[[int], object] | None = None,
) -> list[list[float]]:
    """Embed in batches, a few requests at a time, keeping input order. `on_batch` gets the
    size of each finished batch, for progress."""
    batches = [texts[i : i + BATCH_SIZE] for i in range(0, len(texts), BATCH_SIZE)]
    results: list[list[list[float]]] = [[] for _ in batches]
    gate = asyncio.Semaphore(CONCURRENCY)

    async def run(index: int) -> None:
        async with gate:
            vectors = await embedder.embed(batches[index])
        if len(vectors) != len(batches[index]):
            raise EmbeddingError("the embedding backend returned the wrong number of vectors")
        results[index] = vectors
        if on_batch:
            on_batch(len(vectors))

    try:
        async with asyncio.TaskGroup() as group:
            for index in range(len(batches)):
                group.create_task(run(index))
    except* EmbeddingError as failures:
        first = failures.exceptions[0]
        raise first from first.__cause__  # keep the backend's own error as the cause
    return [vector for batch in results for vector in batch]
