"""Confirm the OpenAI key works and the configured models are available to it.

    uv run --env-file .env python scripts/check_openai.py [candidate-chat-model ...]

Embeds one Azerbaijani sentence with the configured embedding model and checks the
vector size against the pgvector column, then checks each candidate generation model.
Reads OPENAI_API_KEY from the environment. Prints no secrets.
"""

import asyncio
import sys

import openai
from openai import AsyncOpenAI

from abb_rag.models import EMBEDDING_DIMENSIONS

EMBEDDING_MODEL = "text-embedding-3-small"
SAMPLE = "Kart ilə xarici bankomatdan nağd pul çıxarışı üçün komissiya nə qədərdir?"


async def main(chat_models: list[str]) -> int:
    try:
        client = AsyncOpenAI()
    except openai.OpenAIError as exc:
        print(f"FAIL  client: {exc}")
        return 1

    failures = 0
    try:
        response = await client.embeddings.create(
            model=EMBEDDING_MODEL, input=SAMPLE, dimensions=EMBEDDING_DIMENSIONS
        )
        size = len(response.data[0].embedding)
        ok = size == EMBEDDING_DIMENSIONS
        failures += not ok
        print(f"{'OK  ' if ok else 'FAIL'}  {EMBEDDING_MODEL}: {size} dimensions")
    except openai.OpenAIError as exc:
        failures += 1
        print(f"FAIL  {EMBEDDING_MODEL}: {type(exc).__name__}: {exc}")

    for model in chat_models:
        try:
            await client.models.retrieve(model)
            print(f"OK    {model}: available")
        except openai.OpenAIError as exc:
            failures += 1
            print(f"FAIL  {model}: {type(exc).__name__}: {exc}")

    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main(sys.argv[1:])))
