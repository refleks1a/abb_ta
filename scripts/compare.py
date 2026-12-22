"""Compare search methods or answer models on the labeled questions, and record everything.

    uv run --env-file .env python scripts/compare.py retrieval [--runs 3]
    uv run --env-file .env python scripts/compare.py models    [--runs 2]
    uv run --env-file .env python scripts/compare.py final     [--runs 5]

`final` and `unseen` check the app as it ships on questions that nothing was tuned on: the
`holdout` cases, and the generated ones (`make_cases.py`), whose questions are not printed.
Each configuration answers every `dev` case with the RAG service's own code, on the frozen
snapshot; only what is compared differs. All answers are shuffled and run side by side, so the
configurations meet the same network and load.
Measured per answer:

- evidence among the first five passages, and among all the model saw at first;
- whether the answer cites a passage that holds the evidence;
- whether it states the expected facts and contradicts none, by a judge model that sees only
  the question, the expected facts and the answer, not which configuration wrote it;
- time to first words, tokens, and cost at the prices below.

With Langfuse keys in the environment, the same run also appears there: an experiment per
configuration and repeat, and a trace per answer (see `langfuse_report.py`).

The result goes to `eval/results/`, with the commit, the snapshot's checksum, the models, the
prompt version and the search settings.
"""

import argparse
import asyncio
import json
import random
import statistics
import subprocess
import sys
import time
from collections import defaultdict
from collections.abc import AsyncGenerator, Sequence
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from typing import Any, cast

from eval_support import (
    EVAL,
    FROZEN_CHECKSUM,
    dev_cases,
    frozen_dataset,
    generated_cases,
    holdout_cases,
    holds_evidence,
    local_settings,
    open_service,
    openai_key,
)
from langfuse_report import Report, configured, connect, upload_cases
from openai import AsyncOpenAI, OpenAIError

from abb_contracts.chat import (
    AnswerRequest,
    DeltaEvent,
    DoneEvent,
    ErrorEvent,
    PastTurn,
    PlacesEvent,
    RowEvent,
    Source,
    SourcesEvent,
    StatusEvent,
)
from abb_contracts.snapshots import SearchMode
from abb_rag.answer_model import (
    AnswerModel,
    ChatMessage,
    GenerationError,
    JsonSchema,
    OpenAIAnswerModel,
    ToolCall,
    ToolSchema,
    Usage,
)
from abb_rag.answering import AnswerService, answer_events
from abb_rag.cards import load_catalog
from abb_rag.prompts import PROMPT_VERSION

JUDGE = "gpt-6.1-terra"
BASELINE = "gpt-6-luna"
# US dollars per million tokens, input and output, standard tier without caching, from
# developers.openai.com/api/docs/pricing on 2026-12-22.
PRICES = {
    "gpt-6-luna": (0.10, 0.50),
    "gpt-5.4-mini": (0.75, 4.50),
    "gpt-6.1-terra": (1.00, 5.00),
    "gpt-6.2-sol": (2.00, 10.00),
}


class ResponsesModel:
    """The answer model through the Responses API, which allows reasoning with tools. Used
    only here, to see whether reasoning is worth its wait."""

    def __init__(self, key: str, model: str, max_output_tokens: int, effort: str) -> None:
        self.model, self.max_output_tokens, self.effort = model, max_output_tokens, effort
        self._client = AsyncOpenAI(api_key=key, max_retries=2, timeout=120)

    async def stream(
        self,
        messages: Sequence[ChatMessage],
        tools: Sequence[ToolSchema] = (),
        safety_identifier: str | None = None,
        schema: JsonSchema | None = None,
    ) -> AsyncGenerator[str | ToolCall | Usage]:
        request: dict[str, Any] = {
            "model": self.model,
            "input": [item for message in messages for item in _as_items(message)],
            "reasoning": {"effort": self.effort},
            "max_output_tokens": self.max_output_tokens * 4,  # reasoning counts as output
            "store": False,
            "stream": True,
        }
        if tools:
            flat = [{"type": "function", **tool["function"]} for tool in tools]
            request |= {"tools": flat, "parallel_tool_calls": False}
        if schema:
            fmt = {"type": "json_schema", "name": "reply", "strict": True, "schema": schema}
            request["text"] = {"format": fmt}
        call: ToolCall | None = None
        try:
            async for event in await self._client.responses.create(**request):
                if event.type == "response.output_text.delta":
                    yield event.delta
                elif (
                    event.type == "response.output_item.done" and event.item.type == "function_call"
                ):
                    call = ToolCall(event.item.call_id, event.item.name, event.item.arguments)
                elif event.type == "response.completed" and event.response.usage:
                    usage = event.response.usage
                    yield Usage(usage.input_tokens, usage.output_tokens)
        except OpenAIError as exc:
            raise GenerationError(f"The answer model failed: {type(exc).__name__}") from exc
        if call:
            yield call


def _as_items(message: ChatMessage) -> list[dict[str, Any]]:
    """A chat message as Responses API input."""
    if message["role"] == "tool":
        output = message["content"]
        call_id = message["tool_call_id"]
        return [{"type": "function_call_output", "call_id": call_id, "output": output}]
    if message.get("tool_calls"):
        return [
            {"type": "function_call", "call_id": call["id"], **call["function"]}
            for call in message["tool_calls"]
        ]
    return [{"role": message["role"], "content": message["content"]}]


@dataclass(frozen=True)
class Setup:
    """One configuration. `effort` other than "none" goes through the Responses API."""

    name: str
    mode: SearchMode = SearchMode.HYBRID
    model: str = BASELINE
    effort: str = "none"
    passages: int | None = None  # the service's own setting when None

    def service(self, base: AnswerService, key: str, max_tokens: int) -> AnswerService:
        model: AnswerModel = (
            OpenAIAnswerModel(key, self.model, max_tokens, self.effort)
            if self.effort == "none"
            else ResponsesModel(key, self.model, max_tokens, self.effort)
        )
        passages = self.passages or base.passages
        return replace(base, mode=self.mode, model=model, passages=passages)


EXPERIMENTS = {
    "retrieval": [Setup("dense", mode=SearchMode.DENSE), Setup("hybrid")],
    "models": [
        Setup("luna"),
        Setup("luna, reasoning low", effort="low"),
        Setup("5.4-mini", model="gpt-5.4-mini"),
        Setup("terra", model="gpt-6.1-terra"),
        Setup("sol, reasoning low", model="gpt-6.2-sol", effort="low"),
    ],
    "passages": [Setup(f"{count} passages", passages=count) for count in (8, 12, 16)],
    "final": [Setup("as shipped")],
    "unseen": [Setup("as shipped")],
}


@dataclass
class Result:
    setup: str
    case: str
    top5: bool = False
    seen: bool = False
    cited: bool = False
    correct: bool | None = None
    kind: str = ""
    why: str = ""
    first_words: float | None = None
    tokens_in: int = 0
    tokens_out: int = 0
    tools: tuple[str, ...] = ()
    answer: str = ""
    error: str | None = None
    # What the model saw, for Langfuse; left out of the recorded results.
    sources: list[dict[str, Any]] = field(default_factory=list)


def scores(result: Result) -> dict[str, tuple[float | bool, str | None]]:
    """A result as Langfuse scores, each with a comment."""
    values: dict[str, tuple[float | bool, str | None]] = {
        "correct": (bool(result.correct), result.why or None),
        "evidence in top 5": (result.top5, None),
        "evidence seen": (result.seen, None),
        "evidence cited": (result.cited, None),
    }
    if result.first_words is not None:
        values["seconds to first words"] = (round(result.first_words, 2), None)
    return values


async def answer(
    service: AnswerService, dataset_id: Any, catalog: Any, setup: str, case: dict[str, Any]
) -> Result:
    result = Result(setup, case["id"])
    history = [PastTurn(question=q, answer="(answered)") for q in case.get("previous", [])]
    request = AnswerRequest(dataset_id=dataset_id, question=case["question"], history=history)
    sources: dict[Any, Source] = {}
    first_search = True
    started = time.perf_counter()
    async for event in answer_events(service, request, catalog, "compare", True):
        if isinstance(event, StatusEvent) and event.stage != "writing":
            result.answer, result.first_words = "", None
        elif isinstance(event, SourcesEvent):
            sources = {source.passage_id: source for source in event.sources}
            result.sources = [
                {
                    "page": source.page_url,
                    "section": " > ".join(source.heading_path),
                    "text": source.text[:300],
                    "holds_evidence": holds_evidence(case, source),
                }
                for source in event.sources
            ]
            if first_search:
                hits = [holds_evidence(case, source) for source in event.sources]
                result.top5, result.seen, first_search = any(hits[:5]), any(hits), False
        elif isinstance(event, DeltaEvent | RowEvent | PlacesEvent):
            result.first_words = result.first_words or time.perf_counter() - started
            result.answer += event.text if isinstance(event, DeltaEvent) else _plain(event)
        elif isinstance(event, ErrorEvent):
            result.error = event.message
        elif isinstance(event, DoneEvent):
            result.answer = event.replacement or result.answer
            cited = [sources[id_] for id_ in event.cited_passage_ids if id_ in sources]
            result.cited = any(holds_evidence(case, source) for source in cited)
            result.tools = tuple(step.tool for step in event.steps)
            if event.usage:
                result.tokens_in = event.usage.input_tokens
                result.tokens_out = event.usage.output_tokens
    return result


def _plain(event: RowEvent | PlacesEvent) -> str:
    if isinstance(event, RowEvent):
        return f"{event.attribute}: {' | '.join(cell.text for cell in event.cells)}\n"
    return "\n".join([event.title, *(f"{p.name}, {p.address}" for p in event.places)])


JUDGE_PROMPT = """\
You grade an answer about a bank against facts known to be right. `correct` is true when the \
answer states every expected fact, in any wording or language, and contradicts none of them. \
Extra correct detail is fine. A missing value, a wrong number, unit or condition, or "the data \
does not say" makes it false. Where the expected facts offer alternatives ("Or: ..."), one is \
enough. `why` is one short sentence. `kind` says how the answer would leave the customer:
- "right": every expected fact is there (the same as `correct`);
- "incomplete": what it says about the question agrees with the expected facts, but a part of \
them is missing;
- "conflicting": it gives the expected fact and also a different one, for instance because two \
pages of the bank disagree;
- "not_found": it says that the data holds no answer, and states no wrong fact;
- "wrong": it states something that contradicts the expected facts, without giving them, or \
answers another question.
"""
KINDS = ("right", "incomplete", "conflicting", "not_found", "wrong")
JUDGE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["why", "correct", "kind"],
    "properties": {
        "why": {"type": "string"},
        "correct": {"type": "boolean"},
        "kind": {"type": "string", "enum": list(KINDS)},
    },
}


async def judge(client: AsyncOpenAI, case: dict[str, Any], result: Result) -> None:
    if result.error:
        result.correct, result.why, result.kind = False, result.error, "error"
        return
    facts = "\n".join(f"- {fact}" for fact in case["expected"])
    asked = " / ".join([*case.get("previous", []), case["question"]])
    content = f"Question: {asked}\n\nExpected facts:\n{facts}\n\nAnswer:\n{result.answer}"
    schema = {"name": "grade", "strict": True, "schema": JUDGE_SCHEMA}
    response = await client.chat.completions.create(
        model=JUDGE,
        messages=[
            {"role": "system", "content": JUDGE_PROMPT},
            {"role": "user", "content": content},
        ],
        response_format=cast(Any, {"type": "json_schema", "json_schema": schema}),
        reasoning_effort="low",
        max_completion_tokens=2000,
    )
    grade = json.loads(response.choices[0].message.content or "{}")
    result.correct, result.why = bool(grade.get("correct")), str(grade.get("why", ""))
    result.kind = "right" if result.correct else str(grade.get("kind", ""))


def summarize(results: list[Result], model: str) -> dict[str, Any]:
    price_in, price_out = PRICES[model]
    times = sorted(r.first_words for r in results if r.first_words is not None)
    return {
        "answers": len(results),
        "evidence_in_top_5": sum(r.top5 for r in results),
        "evidence_seen": sum(r.seen for r in results),
        "cites_evidence": sum(r.cited for r in results),
        "correct": sum(bool(r.correct) for r in results),
        **{f"  {kind}": sum(r.kind == kind for r in results) for kind in KINDS[1:]},
        "searched_again": sum("search" in r.tools for r in results),
        "errors": sum(r.error is not None for r in results),
        "first_words_median_s": round(statistics.median(times), 2) if times else None,
        "first_words_p90_s": round(times[int(len(times) * 0.9)], 2) if times else None,
        "tokens_in_mean": round(statistics.mean(r.tokens_in for r in results)),
        "tokens_out_mean": round(statistics.mean(r.tokens_out for r in results)),
        "usd_per_1000_answers": round(
            statistics.mean(r.tokens_in * price_in + r.tokens_out * price_out for r in results)
            / 1000,
            2,
        ),
    }


def git_commit() -> str:
    """The commit, marked when tracked files differ from it. Results do not count: one run
    writes them just before the next."""

    def git(*command: str) -> str:
        done = subprocess.run(["git", *command], capture_output=True, text=True, check=False)
        return done.stdout.strip()

    changed = git("status", "--porcelain", "-uno", "--", ":/", ":(top,exclude)eval/results")
    return git("rev-parse", "--short", "HEAD") + ("-dirty" if changed else "")


def cases_for(experiment: str) -> list[dict[str, Any]]:
    if experiment == "final":
        return holdout_cases()
    if experiment in ("passages", "unseen"):
        return generated_cases("dev" if experiment == "passages" else "holdout")
    return dev_cases()


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("experiment", choices=list(EXPERIMENTS))
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--parallel", type=int, default=8)
    args = parser.parse_args()
    key, settings = openai_key(), local_settings()
    base = open_service(settings, key)
    async with base.sessions() as session:
        dataset = await frozen_dataset(session)
        catalog = await load_catalog(session, dataset.id)
    setups = EXPERIMENTS[args.experiment]
    cases = cases_for(args.experiment)
    tuning = args.experiment in ("retrieval", "models")
    services = {
        setup.name: setup.service(base, key, settings.answer_max_output_tokens) for setup in setups
    }
    client = AsyncOpenAI(api_key=key, max_retries=3, timeout=60)
    slots = asyncio.Semaphore(args.parallel)

    commit = await asyncio.to_thread(git_commit)
    report: Report | None = None
    if configured() and tuning:  # only these cases are in Langfuse
        langfuse = connect()
        items = await asyncio.to_thread(upload_cases, langfuse, cases)
        about = {"commit": commit, "snapshot": FROZEN_CHECKSUM, "prompt": str(PROMPT_VERSION)}
        report = Report(langfuse, items, about, scores)

    async def one(setup: Setup, case: dict[str, Any], repeat: int) -> Result:
        job = (setup.name, repeat, case["id"])
        async with slots:
            made = answer(services[setup.name], dataset.id, catalog, setup.name, case)
            context = report.context_of(job) if report else None
            result = await asyncio.create_task(made, context=context)
        await judge(client, case, result)
        if report:
            report.show_sources(job, result.sources)
            report.finish(job, result)
        return result

    jobs = [(setup, case, run) for setup in setups for case in cases for run in range(args.runs)]
    random.Random(1).shuffle(jobs)
    if report:
        names = [(setup.name, run, case["id"]) for setup, case, run in jobs]
        await report.open(args.experiment, commit, names)
    started = time.perf_counter()
    results = await asyncio.gather(*(one(setup, case, run) for setup, case, run in jobs))

    by_setup: dict[str, list[Result]] = defaultdict(list)
    for result in results:
        by_setup[result.setup].append(result)
    summary = {setup.name: summarize(by_setup[setup.name], setup.model) for setup in setups}
    hidden = {"sources", "answer", "why"} if args.experiment == "unseen" else {"sources"}
    record = {
        "experiment": args.experiment,
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "commit": commit,
        "snapshot": FROZEN_CHECKSUM,
        "chunker_version": dataset.chunker_version,
        "embedding_model": dataset.embedding_model,
        "prompt_version": PROMPT_VERSION,
        "judge": JUDGE,
        "search": asdict(base.search),
        "passages": base.passages,
        "runs": args.runs,
        "setups": [asdict(setup) for setup in setups],
        "summary": summary,
        "results": [
            {name: value for name, value in asdict(result).items() if name not in hidden}
            for result in sorted(results, key=lambda r: (r.case, r.setup))
        ],
    }
    path = EVAL / "results" / f"{datetime.now(UTC):%Y-%m-%d}-{args.experiment}.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(record, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")

    for name, row in summary.items():
        print(f"\n{name}")
        for metric, value in row.items():
            print(f"  {metric:22} {value}")
    if args.experiment == "unseen":  # reading them would make them tuning cases
        print(f"\n{path.name}")
        return 0
    print("\nWrong or uncited answers:")
    wrong: dict[tuple[str, str], list[str]] = defaultdict(list)
    for result in results:
        if not result.correct or not result.cited:
            label = ("" if result.correct else "wrong") + ("" if result.cited else " uncited")
            wrong[result.case, result.setup].append(f"{label.strip()}: {result.why[:110]}")
    for (case_id, name), reasons in sorted(wrong.items()):
        print(f"  {case_id} [{name}] {len(reasons)}x {reasons[0]}")
    print(f"\n{path.name}; took {time.perf_counter() - started:.0f} s")
    for url in await report.close() if report else []:
        print(url)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
