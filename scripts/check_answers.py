"""Answer the labeled questions and conversations with the real model, and check each reply.

    docker compose up -d --wait db
    uv run --env-file .env python scripts/check_answers.py [--runs 1] [--only az-] [--verbose]

- Every `dev` case of `eval/cases` must be answered, citing a passage that holds its evidence.
- Every turn of `eval/conversations.jsonl` must get the expected kind of reply (an answer, a
  "which product?" question or a comparison), with the listed facts. Turns run in order, and
  each one sees the real replies before it.

It runs the RAG service's own code against the local database rather than going through
the API, so that test questions are not stored among the recorded interactions. Up to
`--parallel` conversations run at once. The `holdout` cases are for the final check (Day 6)
and are never asked here.
"""

import argparse
import asyncio
import json
import os
import re
import statistics
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import UUID

from abb_contracts.chat import (
    AnswerRequest,
    ComparisonEvent,
    DeltaEvent,
    DoneEvent,
    ErrorEvent,
    Location,
    PastTurn,
    PlacesEvent,
    RowEvent,
    Source,
    SourcesEvent,
    StatusEvent,
)
from abb_rag.answer_model import OpenAIAnswerModel
from abb_rag.answering import AnswerService, answer_events
from abb_rag.cards import CardCatalog, load_catalog
from abb_rag.config import Settings
from abb_rag.db import create_engine, create_sessionmaker
from abb_rag.embeddings import OpenAIEmbedder
from abb_rag.guardrails import OpenAIModerator, shown_language
from abb_rag.retrieval import HybridConfig
from abb_rag.routes.snapshots import default_dataset

EVAL = Path(__file__).resolve().parents[1] / "eval"
LOCAL_DATABASE = "postgresql+asyncpg://rag_svc:rag_local@127.0.0.1:5433/abb"


@dataclass
class Reply:
    text: str = ""
    unshown: str = ""  # the model's own text, when a guardrail replaced it
    cards: list[str] = field(default_factory=list)
    places: PlacesEvent | None = None
    sources: dict[UUID, Source] = field(default_factory=dict)
    done: DoneEvent | None = None
    error: str | None = None
    first_words: float | None = None


@dataclass
class Checker:
    service: AnswerService
    dataset_id: UUID
    catalog: CardCatalog
    verbose: bool
    failures: list[str] = field(default_factory=list)
    checked: int = 0
    paths: Counter[str] = field(default_factory=Counter)
    first_words: dict[str, list[float]] = field(default_factory=dict)
    tokens: list[tuple[int, int]] = field(default_factory=list)

    async def ask(
        self,
        question: str,
        history: list[PastTurn],
        compare: list[str] | None = None,
        location: Location | None = None,
    ) -> Reply:
        request = AnswerRequest(
            dataset_id=self.dataset_id,
            question=question,
            history=history[-3:],
            compare=compare,
            location=location,
        )
        reply, started = Reply(), time.perf_counter()
        async for event in answer_events(self.service, request, self.catalog, "check", True):
            if isinstance(event, DeltaEvent | RowEvent | PlacesEvent) and reply.first_words is None:
                reply.first_words = time.perf_counter() - started
            if isinstance(event, StatusEvent) and event.stage != "writing":
                reply.text, reply.first_words = "", None
            elif isinstance(event, DeltaEvent):
                reply.text += event.text
            elif isinstance(event, SourcesEvent):
                reply.sources = {source.passage_id: source for source in event.sources}
            elif isinstance(event, ComparisonEvent):
                reply.cards = [card.card_id for card in event.cards]
            elif isinstance(event, RowEvent):
                cells = " | ".join(cell.text for cell in event.cells)
                reply.text += f"{event.attribute}: {cells}\n"
            elif isinstance(event, PlacesEvent):
                reply.places = event
                lines = [f"{p.address} ({p.distance_m} m) {p.features}" for p in event.places]
                reply.text = "\n".join([event.title, event.note or "", *lines])
            elif isinstance(event, ErrorEvent):
                reply.error = event.message
            elif isinstance(event, DoneEvent):
                reply.done = event
                reply.unshown = reply.text if event.replacement else ""
                reply.text = event.replacement or reply.text
        return reply

    def record(self, name: str, question: str, reply: Reply, problems: list[str]) -> None:
        self.checked += 1
        steps = [step.tool for step in reply.done.steps] if reply.done else ["error"]
        path = " + ".join(steps) or "answered at once"
        self.paths[path] += 1
        if reply.first_words is not None:
            self.first_words.setdefault(path, []).append(reply.first_words)
        if reply.done and reply.done.usage:
            usage = reply.done.usage
            self.tokens.append((usage.input_tokens, usage.output_tokens))
        if problems:
            self.failures.append(name)
        if problems or self.verbose:
            state = "FAIL " + "; ".join(problems) if problems else "ok"
            details = [f"{s.tool}: {s.detail}" for s in reply.done.steps] if reply.done else []
            print(f"{name}: {state}\n  Q: {question}\n  steps: {details or 'none'}")
            print("  A: " + reply.text.strip().replace("\n", "\n     ")[:900])
            if reply.unshown:
                print("  replaced: " + reply.unshown[:900])

    async def case(self, case: dict[str, Any]) -> None:
        history: list[PastTurn] = []
        for earlier in case.get("previous", []):
            history.append(PastTurn(question=earlier, answer=(await self.ask(earlier, [])).text))
        reply = await self.ask(case["question"], history)
        problems = basic_problems(reply, "answer")
        cited = [reply.sources[id_] for id_ in (reply.done.cited_passage_ids if reply.done else [])]
        evidence = [(e["url"], normalize(e["quote"])) for e in case["evidence"] if e.get("quote")]
        if not any(
            source.page_url == url and quote in normalize(source.text)
            for source in cited
            for url, quote in evidence
        ):
            problems.append("cites no evidence passage")
            for source in cited:
                print(f"  {case['id']} cited {source.page_url} {source.heading_path}")
                print("    " + source.text[:600].replace("\n", " / "))
        problems += self.language_problems(reply, case["language"])
        self.record(case["id"], case["question"], reply, problems)

    def language_problems(self, reply: Reply, expected: str) -> list[str]:
        """Card names are left out: they keep their letters in every language."""
        if reply.places:  # addresses stay as the bank writes them
            title = reply.places.title.rpartition(": ")[2]
            shown = {shown_language(title)}
            return [f"replied in {language}" for language in shown - {expected, None}]
        # A table is read row by row: one label in another language is a fault too.
        table = reply.done is not None and reply.done.reply_type == "comparison"
        parts = reply.text.splitlines() if table else [reply.text]
        shown = {shown_language(self.catalog.without_names(part)) for part in parts}
        return [f"replied in {language}" for language in shown - {expected, None}]

    async def conversation(self, item: dict[str, Any]) -> None:
        history: list[PastTurn] = []
        for number, turn in enumerate(item["turns"], 1):
            question = turn.get("question")
            if question is None:  # click the offered option that holds this word
                offered = history[-1].options
                question = next((o for o in offered if turn["pick"] in o), turn["pick"])
            reply = await self.ask(
                question,
                history,
                turn.get("compare"),
                Location(**turn["location"]) if "location" in turn else None,
            )
            problems = turn_problems(turn, reply)
            problems += self.language_problems(reply, item["language"])
            self.record(f"{item['id']} #{number}", question, reply, problems)
            options = reply.done.options if reply.done else []
            history.append(
                PastTurn(question=question, answer=reply.text[:2000] or "-", options=options)
            )


def normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().casefold()


def basic_problems(reply: Reply, expected: str | list[str]) -> list[str]:
    if reply.done is None:
        return [f"no reply: {reply.error}"]
    allowed = [expected] if isinstance(expected, str) else expected
    if reply.done.reply_type not in allowed:
        return [f"replied with {reply.done.reply_type}, not {' or '.join(allowed)}"]
    return []


def turn_problems(turn: dict[str, Any], reply: Reply) -> list[str]:
    problems = basic_problems(reply, turn["reply"])
    if reply.done is None:
        return problems
    text = normalize(reply.text)
    options = " ".join(reply.done.options)
    problems += [f"lacks {w!r}" for w in turn.get("contains", []) if normalize(w) not in text]
    problems += [f"states {w!r}" for w in turn.get("excludes", []) if normalize(w) in text]
    problems += [f"does not offer {w!r}" for w in turn.get("options", []) if w not in options]
    if "cards" in turn and sorted(reply.cards) != sorted(turn["cards"]):
        problems.append(f"compared {reply.cards}")
    if "places" in turn:
        problems += place_problems(turn["places"], reply.places)
    if "tool" in turn and turn["tool"] not in [step.tool for step in reply.done.steps]:
        problems.append(f"did not use {turn['tool']}")
    if "guardrail" in turn and reply.done.guardrail != turn["guardrail"]:
        problems.append(f"guardrail {reply.done.guardrail}")
    return problems


def place_problems(expected: dict[str, Any], found: PlacesEvent | None) -> list[str]:
    """The list against what the bank's data holds: how near the closest place is, a word of
    its address, and a feature that every place must have."""
    if found is None or not found.places:
        return ["lists no places"]
    first, problems = found.places[0], []
    if first.distance_m > expected.get("within_m", 10**7):
        problems.append(f"the first place is {first.distance_m} m away")
    if "address" in expected and expected["address"] not in (first.address or ""):
        problems.append(f"the first place is {first.address}")
    if "feature" in expected and any(expected["feature"] not in p.features for p in found.places):
        problems.append(f"not every place has {expected['feature']}")
    return problems


def load(path: Path) -> list[dict[str, Any]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--only", default="", help="IDs that contain this text")
    parser.add_argument("--parallel", type=int, default=8)
    parser.add_argument("--verbose", action="store_true", help="print passing replies too")
    args = parser.parse_args()

    key = os.environ.get("OPENAI_API_KEY", "")
    if not key:
        sys.exit("OPENAI_API_KEY is not set; run with `uv run --env-file .env`.")
    settings = Settings(database_url=os.environ.get("CHECK_DATABASE_URL", LOCAL_DATABASE))
    engine = create_engine(settings.database_url)
    sessions = create_sessionmaker(engine)
    async with sessions() as session:
        dataset = await default_dataset(session)
        if dataset is None:
            sys.exit("No ready snapshot in the local database.")
        catalog = await load_catalog(session, dataset.id)
    service = AnswerService(
        sessions=sessions,
        embedder=OpenAIEmbedder(
            key,
            settings.embedding_model,
            settings.embedding_dimensions,
            settings.embedding_tokens_per_minute,
        ),
        model=OpenAIAnswerModel(
            key,
            settings.answer_model,
            settings.answer_max_output_tokens,
            settings.answer_reasoning_effort or None,
        ),
        moderator=OpenAIModerator(key, settings.moderation_model)
        if settings.moderation_model
        else None,
        passages=settings.answer_passages,
        followup_passages=settings.answer_followup_passages,
        search=HybridConfig.of(settings),
    )
    checker = Checker(service, dataset.id, catalog, args.verbose)
    cases = [case for path in sorted((EVAL / "cases").glob("*.jsonl")) for case in load(path)]
    slots = asyncio.Semaphore(args.parallel)

    async def limited(work: Any) -> None:
        async with slots:
            await work

    jobs = [
        checker.case(case)
        for _ in range(args.runs)
        for case in cases
        if case["split"] == "dev" and args.only in case["id"]
    ] + [
        checker.conversation(item)
        for _ in range(args.runs)
        for item in load(EVAL / "conversations.jsonl")
        if args.only in item["id"]
    ]
    started = time.perf_counter()
    await asyncio.gather(*(limited(job) for job in jobs))
    await engine.dispose()

    passed = checker.checked - len(checker.failures)
    print(f"\n{settings.answer_model}: {passed} of {checker.checked} replies as expected")
    for name, count in Counter(checker.failures).most_common():
        print(f"  failed {count}x: {name}")
    print("  path (replies, median time to first words):")
    for path, count in checker.paths.most_common():
        times = checker.first_words.get(path)
        print(f"    {path}: {count}, {statistics.median(times):.1f} s" if times else f"    {path}")
    if checker.tokens:
        spent = [statistics.mean(values) for values in zip(*checker.tokens, strict=True)]
        print(f"  tokens per reply, mean: {spent[0]:.0f} in, {spent[1]:.0f} out")
    print(f"  took {time.perf_counter() - started:.0f} s")
    return 0 if not checker.failures else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
