from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from abb_contracts.export import (
    CrawlReport,
    CrawlSummary,
    DatasetExport,
    Extraction,
    FaqBlock,
    Page,
    SourceRef,
    TableBlock,
    Term,
    TermsBlock,
    UrlOutcome,
    UrlReport,
)
from abb_contracts.health import CheckStatus, DependencyCheck, ReadinessReport

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)


def _export() -> DatasetExport:
    page = Page(
        url="https://abb-bank.az/az/ferdi/kartlar/example",
        canonical_url="https://abb-bank.az/az/ferdi/kartlar/example",
        title="Example card",
        language="az",
        collected_at=NOW,
        content_hash="sha256:abc",
        extraction=Extraction.CMS,
        breadcrumb=["Fərdi", "Kartlar"],
        blocks=[
            TableBlock(
                rows=[["Service", "Domestic ATM", "Foreign ATM"], ["Cash withdrawal", "0%", "1%"]],
                footnotes=["* Minimum 1 AZN"],
            ),
            FaqBlock(question="How do I order?", answer="Online."),
        ],
    )
    return DatasetExport(
        source="https://abb-bank.az",
        scraper_version="0.1.0",
        generated_at=NOW,
        pages=[page],
        crawl=_report().summary,
    )


def _report() -> CrawlReport:
    urls = [
        UrlReport(url="https://abb-bank.az/a", outcome=UrlOutcome.EXTRACTED, http_status=200),
        UrlReport(url="https://abb-bank.az/x.zip", outcome=UrlOutcome.SKIPPED, reason="not HTML"),
        UrlReport(url="https://abb-bank.az/y", outcome=UrlOutcome.SKIPPED, reason="not HTML"),
    ]
    summary = CrawlSummary.of(NOW, NOW, ["https://abb-bank.az/sitemap.xml"], urls)
    return CrawlReport(summary=summary, urls=urls)


def test_export_round_trips_through_json_with_typed_blocks() -> None:
    original = _export()
    parsed = DatasetExport.model_validate_json(original.model_dump_json())

    assert parsed == original
    assert isinstance(parsed.pages[0].blocks[0], TableBlock)
    assert parsed.pages[0].blocks[0].footnotes == ["* Minimum 1 AZN"]
    assert isinstance(parsed.pages[0].blocks[1], FaqBlock)


def test_crawl_summary_counts_outcomes_and_reasons() -> None:
    report = _report()
    assert report.summary.outcomes == {
        UrlOutcome.EXTRACTED: 1,
        UrlOutcome.SKIPPED: 2,
        UrlOutcome.FAILED: 0,
    }
    assert report.summary.reasons == {"skipped: not HTML": 2}
    assert report.count(UrlOutcome.SKIPPED) == 2


def test_unknown_fields_are_rejected() -> None:
    payload = _export().model_dump(mode="json")
    payload["unexpected"] = True
    with pytest.raises(ValidationError):
        DatasetExport.model_validate(payload)


def test_unknown_block_type_is_rejected() -> None:
    payload = _export().model_dump(mode="json")
    payload["pages"][0]["blocks"].append({"type": "carousel", "text": "?"})
    with pytest.raises(ValidationError):
        DatasetExport.model_validate(payload)


def test_readiness_is_false_when_any_check_fails() -> None:
    checks = [
        DependencyCheck(name="database", status=CheckStatus.OK, latency_ms=1.0),
        DependencyCheck(name="rag", status=CheckStatus.FAIL, latency_ms=5.0, detail="timeout"),
    ]
    assert not ReadinessReport.from_checks("api", "0.1.0", checks).ready
    assert ReadinessReport.from_checks("api", "0.1.0", checks[:1]).ready


def test_terms_keep_multi_condition_values_and_their_cms_source() -> None:
    value = (
        "Kredit üzrə - 2,5% ( min. 2 AZN);\n"
        "Debet üzrə - Aylıq 3 000 AZN-dək pulsuz, 3 000 AZN-dən yuxarı 1% (min. 1 AZN)"
    )
    block = TermsBlock(
        caption="Tariflər",
        items=[Term(label="Komissiya", value=value, cms_id=11861)],
        source=SourceRef(component="tabs.terms-grid", cms_id=1609),
    )
    page = _export().pages[0].model_copy(update={"blocks": [block]})

    parsed = Page.model_validate_json(page.model_dump_json())

    assert isinstance(parsed.blocks[0], TermsBlock)
    assert parsed.blocks[0].items[0].value == value
    assert parsed.blocks[0].source == SourceRef(component="tabs.terms-grid", cms_id=1609)
