"""Command line: `uv run abb-scrape --out data/exports/abb.json`."""

import argparse
import asyncio
import gzip
import sys
from collections import Counter
from pathlib import Path

from abb_contracts.export import DatasetExport, UrlOutcome
from abb_scraper.crawl import CrawlConfig, crawl


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Crawl abb-bank.az into a JSON dataset export.")
    parser.add_argument("--out", type=Path, required=True, help="export file (.json)")
    parser.add_argument("--languages", default="az,en,ru", help="comma-separated (default: all)")
    parser.add_argument("--limit", type=int, help="fetch at most N URLs (for trial runs)")
    parser.add_argument("--include", action="append", default=[], help="only URLs matching regex")
    parser.add_argument("--url", action="append", default=[], help="crawl these URLs, not sitemap")
    parser.add_argument("--concurrency", type=int, default=3)
    parser.add_argument("--delay", type=float, default=0.5, help="seconds each worker waits")
    args = parser.parse_args(argv)

    config = CrawlConfig(
        languages=frozenset(lang.strip() for lang in args.languages.split(",") if lang.strip()),
        concurrency=args.concurrency,
        delay_seconds=args.delay,
        limit=args.limit,
        include=tuple(args.include),
    )
    export, report = asyncio.run(crawl(config, urls=args.url or None))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    payload = export.model_dump_json(exclude_none=True)
    args.out.write_text(payload, encoding="utf-8")
    report_path = args.out.with_name(args.out.stem + ".report.json")
    report_path.write_text(report.model_dump_json(exclude_none=True, indent=1), encoding="utf-8")
    print_summary(export, args.out, payload)
    print(f"  per-URL report: {report_path}", file=sys.stderr)


def print_summary(export: DatasetExport, path: Path, payload: str) -> None:
    summary = export.crawl
    by_extraction = Counter(page.extraction.value for page in export.pages)
    by_language = Counter(page.language for page in export.pages)
    raw = len(payload.encode())
    compressed = len(gzip.compress(payload.encode()))
    lines = [
        f"wrote {path}",
        f"  discovered {sum(summary.outcomes.values())}: "
        + ", ".join(
            f"{outcome.value} {summary.outcomes.get(outcome, 0)}" for outcome in UrlOutcome
        ),
        f"  pages by extraction: {dict(by_extraction)}; by language: {dict(by_language)}",
        f"  size: {raw / 1_048_576:.1f} MiB JSON, {compressed / 1_048_576:.1f} MiB gzip; "
        f"browser localStorage holds about 5 M characters (~{len(payload) / 1e6:.1f} M here)",
        "  not extracted: " + "; ".join(f"{reason} x{n}" for reason, n in summary.reasons.items()),
    ]
    print("\n".join(lines), file=sys.stderr)


if __name__ == "__main__":
    main()
