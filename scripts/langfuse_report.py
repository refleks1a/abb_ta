"""Show a comparison in Langfuse: the labeled cases as a dataset, one experiment per
configuration and repeat, a trace per answer with every step, and its scores.

Only the evaluation uses this. It sends the labeled questions, the answers and the sources
they came from, all of it from the bank's public pages. The app's own traces hold no text.

The answers are still measured by `compare.py`, in its shuffled order. Langfuse's experiment
runner opens a trace per answer and hands its context over here (`context_of`), and gets the
finished answer back (`finish`).
"""

import asyncio
import contextvars
import os
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any

from langfuse import Evaluation, Langfuse

from abb_rag import telemetry

DATASET = "abb-dev-cases"

type Job = tuple[str, int, str]  # configuration, repeat, case ID


def configured() -> bool:
    return bool(os.environ.get("LANGFUSE_PUBLIC_KEY") and os.environ.get("LANGFUSE_SECRET_KEY"))


def connect(**options: Any) -> Langfuse:
    """Langfuse on the RAG service's own tracer, so its steps appear inside each trace."""
    return Langfuse(
        tracer_provider=telemetry.provider(), should_export_span=lambda span: True, **options
    )


def upload_cases(langfuse: Langfuse, cases: Sequence[dict[str, Any]]) -> list[Any]:
    """The cases as dataset items under their own IDs, so a second upload updates them."""
    langfuse.create_dataset(name=DATASET, description="Dev cases of eval/cases, from Git")
    for case in cases:
        langfuse.create_dataset_item(dataset_name=DATASET, id=case["id"], **as_item(case))
    wanted = {case["id"] for case in cases}
    return [item for item in langfuse.get_dataset(DATASET).items if item.id in wanted]


def as_item(case: dict[str, Any]) -> dict[str, Any]:
    return {
        "input": {"question": case["question"], "previous": case.get("previous", [])},
        "expected_output": case["expected"],
        "metadata": {
            "case": case["id"],
            "language": case["language"],
            "tags": ", ".join(case.get("tags", [])),
            "evidence": case["evidence"][0]["url"],
        },
    }


@dataclass
class Report:
    """Runs one Langfuse experiment per configuration and repeat, each in its own thread,
    while the answers are made on the caller's event loop."""

    langfuse: Langfuse
    items: Sequence[Any]
    metadata: dict[str, str]
    scores: Callable[[Any], dict[str, tuple[float | bool, str | None]]]
    _contexts: dict[Job, asyncio.Future[contextvars.Context]] = field(default_factory=dict)
    _results: dict[Job, asyncio.Future[Any]] = field(default_factory=dict)
    _runs: list[asyncio.Future[Any]] = field(default_factory=list)

    async def open(self, experiment: str, commit: str, jobs: Sequence[Job]) -> None:
        """Open a trace for every answer, and return when all of them are open."""
        loop = asyncio.get_running_loop()
        for job in jobs:
            self._contexts[job], self._results[job] = loop.create_future(), loop.create_future()
        runs = sorted({(setup, repeat) for setup, repeat, _ in jobs})
        pool = ThreadPoolExecutor(max_workers=len(runs))
        for setup, repeat in runs:
            name = f"{experiment} {commit}: {setup} #{repeat + 1}"
            self._runs.append(loop.run_in_executor(pool, self._run, loop, name, setup, repeat))
        opened = asyncio.gather(*self._contexts.values())
        ended = asyncio.gather(*self._runs)  # only ends first when it fails
        await asyncio.wait([opened, ended], return_when=asyncio.FIRST_COMPLETED)
        if not opened.done():
            opened.cancel()
            await ended
            raise RuntimeError("Langfuse did not open a trace for every answer.")

    def context_of(self, job: Job) -> contextvars.Context:
        return self._contexts[job].result()

    def show_sources(self, job: Job, sources: list[dict[str, Any]]) -> None:
        """What the model saw, as a step of the answer's trace."""
        self.context_of(job).run(self._sources_step, sources)

    def _sources_step(self, sources: list[dict[str, Any]]) -> None:
        step = self.langfuse.start_observation(name="sources", as_type="retriever", output=sources)
        step.end()

    def finish(self, job: Job, result: Any) -> None:
        self._results[job].set_result(result)

    async def close(self) -> list[str]:
        """Wait for the scores and send everything. Returns the experiments' addresses."""
        ended = await asyncio.gather(*self._runs)
        await asyncio.to_thread(self.langfuse.flush)
        return [run.dataset_run_url for run in ended if run.dataset_run_url]

    def _run(self, loop: asyncio.AbstractEventLoop, name: str, setup: str, repeat: int) -> Any:
        done: dict[str, Any] = {}

        async def task(*, item: Any, **_: Any) -> str:
            case = _metadata(item)["case"]
            job = (setup, repeat, case)
            context = contextvars.copy_context()  # holds the trace just opened
            loop.call_soon_threadsafe(self._contexts[job].set_result, context)
            waiting = asyncio.run_coroutine_threadsafe(_value(self._results[job]), loop)
            done[case] = await asyncio.wrap_future(waiting)
            return str(done[case].answer or done[case].error)

        def scores(*, metadata: dict[str, Any] | None, **_: Any) -> list[Evaluation]:
            values = self.scores(done[(metadata or {})["case"]])
            return [
                Evaluation(
                    name=score,
                    value=value,
                    comment=comment,
                    data_type="BOOLEAN" if isinstance(value, bool) else "NUMERIC",
                )
                for score, (value, comment) in values.items()
            ]

        return self.langfuse.run_experiment(
            name=name,
            run_name=name,
            data=list(self.items),
            task=task,
            evaluators=[scores],
            max_concurrency=len(self.items),
            metadata={**self.metadata, "configuration": setup},
        )


def _metadata(item: Any) -> dict[str, Any]:
    found: dict[str, Any] = item["metadata"] if isinstance(item, dict) else item.metadata
    return found


async def _value(future: asyncio.Future[Any]) -> Any:
    return await future
