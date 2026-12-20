"""Ask each labeled question against the ready snapshot and report where its evidence ranks.

    uv run python scripts/check_retrieval.py [--api http://127.0.0.1:8000] [--limit 10]

A case is found when a hit comes from an evidence URL and contains its quote (case and
spacing ignored). This is the Day 2 smoke check, not the evaluation runner: it uses dense
search only and reports rank, not answer quality.
"""

import argparse
import json
import re
import sys
from pathlib import Path

import httpx

CASES = Path(__file__).resolve().parents[1] / "eval" / "cases"


def normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().casefold()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    parser.add_argument("--limit", type=int, default=10)
    args = parser.parse_args()

    cases = [
        json.loads(line)
        for path in sorted(CASES.glob("*.jsonl"))
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    found = 0
    with httpx.Client(base_url=args.api, timeout=60) as client:
        for case in cases:
            response = client.post(
                "/api/search", json={"query": case["question"], "limit": args.limit}
            )
            response.raise_for_status()
            hits = response.json()["hits"]
            evidence = [
                (item["url"], normalize(item["quote"]))
                for item in case["evidence"]
                if item.get("quote")
            ]
            rank = next(
                (
                    position
                    for position, hit in enumerate(hits, 1)
                    for url, quote in evidence
                    if hit["page_url"] == url and quote in normalize(hit["text"])
                ),
                None,
            )
            found += rank is not None
            top = hits[0] if hits else None
            print(
                f"{case['id']}: {'rank ' + str(rank) if rank else 'not in top ' + str(args.limit)}"
            )
            if top:
                path = " > ".join(top["heading_path"])
                print(f"    top: {top['score']:.3f} {top['page_title']} [{path}]")
    print(f"\n{found} of {len(cases)} cases have their evidence in the top {args.limit}")
    return 0 if found == len(cases) else 1


if __name__ == "__main__":
    sys.exit(main())
