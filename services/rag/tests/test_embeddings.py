"""The embedder waits for its token budget instead of being refused, and reads reset hints."""

import asyncio

import pytest

from abb_rag.embeddings import HashEmbedder, TokenBudget, _reset_seconds, embed_all


async def test_a_request_waits_when_the_minute_budget_is_spent() -> None:
    budget = TokenBudget(per_minute=100)
    await budget.acquire(60)
    await budget.acquire(30)
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(budget.acquire(20), timeout=0.05)


async def test_reported_usage_replaces_the_estimate() -> None:
    budget = TokenBudget(per_minute=100)
    entry = await budget.acquire(90)
    budget.settle(entry, 40)  # the API counted fewer tokens than estimated
    await asyncio.wait_for(budget.acquire(50), timeout=0.05)


@pytest.mark.parametrize(
    ("headers", "seconds"),
    [
        ({"x-ratelimit-reset-tokens": "30.732s"}, 31.232),
        ({"x-ratelimit-reset-tokens": "1m2s"}, 62.5),
        ({"x-ratelimit-reset-tokens": "250ms"}, 0.75),
        ({"retry-after": "7"}, 7.5),
        ({}, None),
    ],
)
def test_reset_hints_are_parsed(headers: dict[str, str], seconds: float | None) -> None:
    result = _reset_seconds(headers)
    assert result == pytest.approx(seconds) if seconds is not None else result is None


async def test_batches_keep_input_order() -> None:
    embedder = HashEmbedder(64)
    texts = [f"mətn {i}" for i in range(600)]
    assert await embed_all(embedder, texts) == await embedder.embed(texts)
