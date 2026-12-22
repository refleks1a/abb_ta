"""Write evaluation questions from randomly chosen passages, half of them never to be looked at.

    uv run --env-file .env python scripts/make_cases.py --count 120

Questions written by hand test what their author thought of. Here chance picks the passage, a
model writes what a customer could ask that it answers, and a second call, which sees only the
question and the passage, checks that it is natural, clear by itself and really answered. Kept
questions go to `eval/generated/dev.jsonl` and `eval/generated/holdout.jsonl` in turn. The
holdout file is for the final check only: read its scores, not its questions.
"""

import argparse
import asyncio
import json
import random
import sys
from typing import Any

from eval_support import EVAL, frozen_dataset, local_settings, normalize, open_service, openai_key
from openai import AsyncOpenAI
from sqlalchemy import select

from abb_contracts.snapshots import PassageType
from abb_rag.models import Page, Passage

WRITER = "gpt-6.1-terra"
LANGUAGES = {"az": ("Azerbaijani", 0.5), "en": ("English", 0.25), "ru": ("Russian", 0.25)}
PDF_SHARE = 0.15  # reports and tariff documents, which customers ask about less

WRITE = """\
You write test questions for the assistant of a bank. You get one passage of the bank's site. \
Write one question in {language} that a customer or visitor would really ask and that this \
passage answers. Ask the way people do: short, in their own words, without copying the passage's \
wording. Name the product, service or person the question is about, since the assistant does not \
know which page you see. Do not mention "the passage" or "the page". `facts` holds only what \
this question asks for, not everything the passage says. `quote` is the shortest piece of the \
passage, copied exactly, that proves the facts. Set `usable` to false when the passage holds no \
concrete fact worth asking about: a slogan, a greeting, navigation, a name without content, an \
announcement of a past event.
"""
CHECK = """\
You check a test question for the assistant of a bank. Set `good` to true only when all of this \
holds: a customer or visitor could really ask it; it is clear by itself, naming what it is \
about, so that only one answer is right; the passage answers it completely; and every expected \
fact is asked for by the question and stated in the passage.
"""


def _schema(**properties: Any) -> dict[str, Any]:
    return {
        "type": "json_schema",
        "json_schema": {
            "name": "reply",
            "strict": True,
            "schema": {
                "type": "object",
                "additionalProperties": False,
                "required": list(properties),
                "properties": properties,
            },
        },
    }


TEXT, FLAG = {"type": "string"}, {"type": "boolean"}
WRITTEN = _schema(usable=FLAG, question=TEXT, facts={"type": "array", "items": TEXT}, quote=TEXT)
CHECKED = _schema(why=TEXT, good=FLAG)


async def _ask(client: AsyncOpenAI, system: str, user: str, schema: Any) -> dict[str, Any]:
    response = await client.chat.completions.create(
        model=WRITER,
        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
        response_format=schema,
        reasoning_effort="low",
        max_completion_tokens=2000,
    )
    reply: dict[str, Any] = json.loads(response.choices[0].message.content or "{}")
    return reply


async def _case(client: AsyncOpenAI, passage: Passage, page: Page) -> dict[str, Any] | None:
    place = " > ".join([page.title, *passage.heading_path])
    shown = f"Page and section: {place}\n\nPassage:\n{passage.display_text}"
    name = LANGUAGES[page.language][0]
    written = await _ask(client, WRITE.format(language=name), shown, WRITTEN)
    quote = written.get("quote", "")
    if not written.get("usable") or len(quote) < 3 or not written.get("facts"):
        return None
    if normalize(quote) not in normalize(passage.display_text):
        return None
    asked = f"Question: {written['question']}\nExpected facts: {written['facts']}\n\n{shown}"
    if not (await _ask(client, CHECK, asked, CHECKED)).get("good"):
        return None
    return {
        "id": f"generated-{str(passage.id)[:8]}",
        "language": page.language,
        "question": written["question"],
        "expected": written["facts"],
        "evidence": [{"url": page.canonical_url, "quote": quote}],
        "tags": ["generated", passage.passage_type],
    }


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--count", type=int, default=120)
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args()
    folder = EVAL / "generated"
    if (folder / "holdout.jsonl").exists():
        sys.exit(
            "eval/generated already exists; a new holdout must be decided on, not overwritten."
        )
    key, chance = openai_key(), random.Random(args.seed)
    service = open_service(local_settings(), key)
    async with service.sessions() as session:
        dataset = await frozen_dataset(session)
        rows = (
            await session.execute(
                select(Passage, Page)
                .join(Page, Passage.page_id == Page.id)
                .where(
                    Passage.dataset_id == dataset.id,
                    Passage.passage_type != PassageType.SERVICE_POINT,
                )
                .order_by(Passage.id)
            )
        ).all()
    picked: list[tuple[Passage, Page]] = []
    for language, (_, share) in LANGUAGES.items():
        for pdf in (True, False):
            pool = [
                (passage, page)
                for passage, page in rows
                if page.language == language
                and page.canonical_url.lower().endswith(".pdf") == pdf
                and len(passage.display_text) >= 60
            ]
            part = share * (PDF_SHARE if pdf else 1 - PDF_SHARE)
            picked += chance.sample(pool, min(len(pool), round(args.count * part * 2.2)))
    chance.shuffle(picked)

    client = AsyncOpenAI(api_key=key, max_retries=4, timeout=90)
    slots = asyncio.Semaphore(24)

    async def one(passage: Passage, page: Page) -> dict[str, Any] | None:
        async with slots:
            return await _case(client, passage, page)

    made = [case for case in await asyncio.gather(*(one(*row) for row in picked)) if case]
    made = made[: args.count]
    folder.mkdir(exist_ok=True)
    for number, split in enumerate(("dev", "holdout")):
        lines = [json.dumps({**c, "split": split}, ensure_ascii=False) for c in made[number::2]]
        (folder / f"{split}.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"{split}: {len(lines)} questions")
    print(f"{len(made)} kept of {len(picked)} passages tried")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
