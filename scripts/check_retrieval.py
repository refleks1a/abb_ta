"""Ask each labeled question against the ready snapshot and report where its evidence ranks.

    uv run python scripts/check_retrieval.py [--mode hybrid|dense] [--split dev|holdout|all]
                                             [--api http://127.0.0.1:8000] [--limit 8]

A case is found when a returned passage comes from an evidence URL and contains its quote
(case and spacing ignored). Every returned passage counts, including the Azerbaijani
versions hybrid search adds after the limit, because the answer model sees them all.

A follow-up case is asked twice: alone, as a search sees it today, and joined to its
previous question, as the answer model's own search will phrase it (Day 4, checkpoint 2).
The joined result is the one counted.

Tune on `dev` only. `holdout` is for the final check (Day 6); looking at it while tuning
would make its result meaningless.
"""

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import httpx
from eval_support import FROZEN_CHECKSUM

CASES = Path(__file__).resolve().parents[1] / "eval" / "cases"


def normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().casefold()


def evidence_rank(case: dict[str, Any], hits: list[dict[str, Any]]) -> int | None:
    evidence = [
        (item["url"], normalize(item["quote"])) for item in case["evidence"] if item.get("quote")
    ]
    return next(
        (
            position
            for position, hit in enumerate(hits, 1)
            for url, quote in evidence
            if hit["page_url"] == url and quote in normalize(hit["text"])
        ),
        None,
    )


def search(
    client: httpx.Client, dataset_id: str, query: str, mode: str, limit: int
) -> list[dict[str, Any]]:
    response = client.post(
        "/api/search", json={"query": query, "limit": limit, "mode": mode, "dataset_id": dataset_id}
    )
    response.raise_for_status()
    hits: list[dict[str, Any]] = response.json()["hits"]
    return hits


def frozen(client: httpx.Client) -> str:
    """The snapshot of the export the labels were checked against, not the current default."""
    for snapshot in client.get("/api/snapshots").json()["snapshots"]:
        if snapshot["checksum"] == FROZEN_CHECKSUM and snapshot["status"] == "ready":
            return str(snapshot["dataset_id"])
    sys.exit("The frozen export is not indexed here; upload it first (eval/README.md).")


def describe(rank: int | None, hits: list[dict[str, Any]]) -> str:
    return f"rank {rank} of {len(hits)}" if rank else f"missing from {len(hits)}"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    parser.add_argument("--mode", choices=["hybrid", "dense"], default="hybrid")
    parser.add_argument("--split", choices=["dev", "holdout", "all"], default="dev")
    parser.add_argument("--limit", type=int, default=8)
    args = parser.parse_args()

    cases = [
        json.loads(line)
        for path in sorted(CASES.glob("*.jsonl"))
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    cases = [case for case in cases if args.split in ("all", case["split"])]
    found: Counter[str] = Counter()
    total: Counter[str] = Counter()
    with httpx.Client(base_url=args.api, timeout=60) as client:
        dataset_id = frozen(client)
        for case in cases:
            kind = "follow-up" if case.get("previous") else "single"
            total[kind] += 1
            line = f"{case['id']}: "
            if kind == "follow-up":
                alone = search(client, dataset_id, case["question"], args.mode, args.limit)
                line += f"alone {describe(evidence_rank(case, alone), alone)}; with context "
            query = " ".join([*case.get("previous", []), case["question"]])
            hits = search(client, dataset_id, query, args.mode, args.limit)
            rank = evidence_rank(case, hits)
            found[kind] += rank is not None
            print(line + describe(rank, hits))
            if rank is None and hits:
                top = hits[0]
                path = " > ".join(top["heading_path"])
                print(f"    top: {top['language']} {top['page_title']} [{path}]")

    print(f"\n{args.mode} search, {args.split} cases, limit {args.limit}:")
    for kind in ("single", "follow-up"):
        if total[kind]:
            print(f"  {kind}: {found[kind]} of {total[kind]} found")
    return 0 if found.total() == total.total() else 1


if __name__ == "__main__":
    sys.exit(main())
