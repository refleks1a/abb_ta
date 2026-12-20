"""Choosing the latest edition of each report type, on titles as the site writes them."""

from datetime import UTC, datetime

from abb_contracts.export import Extraction, LinkedDocument, Page
from abb_scraper.archive import latest_editions, report_kind, reporting_period

NOW = datetime(2026, 12, 20, tzinfo=UTC)
CDN = "https://cdn.abb-bank.az/"


def _quarter(year: int, quarter: int) -> int:
    return year * 4 + quarter - 1


def test_periods_are_read_from_az_en_and_ru_titles() -> None:
    cases = {
        "Maliyyə vəziyyəti: 2026-cı il, III rüb üzrə": _quarter(2026, 3),
        "Likvidlik riski - III rüb, 2019": _quarter(2019, 3),
        "Depozitlər və Qiymətli Kağızlar portfeli 2025, 12 ay üzrə": _quarter(2025, 4),
        "Fərdi maliyyə hesabatları - 31.12.2025": _quarter(2025, 4),
        "Consolidated financial statements - 30.06.2026": _quarter(2026, 2),
        "Liquidity risk, Third quarter of 2026": _quarter(2026, 3),
        "Report on changes in capital structure - 2026, Q3": _quarter(2026, 3),
        "Earning per share: 2019, 3rd quarter": _quarter(2019, 3),
        "Отчет об изменениях в структуре капитала - за III квартал 2026 года": _quarter(2026, 3),
        "Сумма крупных кредитных требований - 2025 г., II кв.": _quarter(2025, 2),
        "Активы, взвешенные по риску - 2019, 2-й квартал": _quarter(2019, 2),
        "Движение денежных средств: За второй квартал 2022 года": _quarter(2022, 2),
        "ABB Sustainability Report 2025": _quarter(2025, 4),
        "Profit and loss: First quarter of 20256": None,  # a typo on the site
        "Digər sənədlər: Emissiya prospekti": None,
    }
    assert {title: reporting_period(title) for title in cases} == cases


def test_a_report_kind_ignores_the_period_and_word_order() -> None:
    assert report_kind("Risk hesabatları: Valyuta riski - 2026, III rüb üzrə") == report_kind(
        "Risk hesabatları: Valyuta riski - 2025, IV rüb"
    )
    assert report_kind("Maliyyə vəziyyəti: 2026-cı il, III rüb üzrə") == "maliyyə vəziyyəti"
    assert report_kind("Mənfəət və zərər: 2016-cı il, I rüb") == "mənfəət və zərər"
    assert report_kind("Отчет об устойчивом развитии ABB за 2025 год") == report_kind(
        "Отчет ABB об устойчивом развитии за 2024 год"
    )


def _archive(path: str, *titled: tuple[str, str], language: str = "az") -> Page:
    return Page(
        url=f"https://abb-bank.az{path}",
        canonical_url=f"https://abb-bank.az{path}",
        title="Hesabatlar",
        language=language,
        collected_at=NOW,
        content_hash="sha256:0",
        extraction=Extraction.CMS,
        blocks=[],
        linked_documents=[LinkedDocument(url=CDN + url, title=title) for url, title in titled],
    )


def test_latest_editions_take_the_newest_of_each_type_and_drop_stale_renames() -> None:
    reports = _archive(
        "/haqqimizda/hesabatlar",
        ("fp-q3.pdf", "Maliyyə vəziyyəti: 2026-cı il, III rüb üzrə"),
        ("fp-q2.pdf", "Maliyyə vəziyyəti: 2026-cı il, II rüb üzrə"),
        ("cur-q3.pdf", "Risk hesabatları: Valyuta riski - 2026, III rüb üzrə"),
        ("int-q3.pdf", "Risk hesabatları: Faiz riski - 2026, III rüb üzrə"),
        ("cur-q2.pdf", "Risk hesabatları: Valyuta riski - 2026, II rüb üzrə"),
        ("col-q4.pdf", "Risk hesabatları: Kreditlərin təminat üzrə bölgüsü - 2025, IV rüb"),
        ("ocp-2018.pdf", "Risk hesabatları: Açıq Valyuta Mövqeyi - 2018"),
        ("hedge.pdf", "Risk hesabatları: Hecinq alətlərinin siyahısı"),
    )
    investor_relations = _archive(
        "/investorlarla-elaqe",
        ("fp-q2.pdf", "Maliyyə vəziyyəti: 2026-cı il, II rüb üzrə"),  # a quarter behind
        ("prospectus.pdf", "Digər sənədlər: Emissiya prospekti"),
    )
    assert latest_editions([investor_relations, reports]) == {
        CDN + "fp-q3.pdf",
        CDN + "cur-q3.pdf",
        CDN + "int-q3.pdf",
        CDN + "col-q4.pdf",  # a type last published within the year is still current
        CDN + "hedge.pdf",  # undated documents are kept
        CDN + "prospectus.pdf",
    }


def test_latest_editions_are_chosen_per_language() -> None:
    az = _archive("/haqqimizda/hesabatlar", ("q3.pdf", "Likvidlik riski - 2026, III rüb üzrə"))
    en = _archive(
        "/en/haqqimizda/hesabatlar",
        ("q3-en.pdf", "Liquidity risk, Third quarter of 2026"),
        ("q2-en.pdf", "Liquidity risk, Second quarter of 2026"),
        language="en",
    )
    assert latest_editions([az, en]) == {CDN + "q3.pdf", CDN + "q3-en.pdf"}


def test_between_pages_the_later_period_wins_and_undated_documents_stay() -> None:
    investor_relations = _archive(
        "/investorlarla-elaqe",
        ("sh-2024.pdf", "Səhmdarlar: Nizamnamə Kapitalının Strukturu - 31.12.2024"),
    )
    documents = _archive(
        "/haqqimizda/senedler",
        ("sh-2025.pdf", "Səhmdarlar: Nizamnamə Kapitalının Strukturu - 31.12.2025"),
        ("sh-2023.pdf", "Səhmdarlar: Nizamnamə Kapitalının Strukturu - 31.12.2023"),
        (
            "terms-2026.pdf",
            "Standart şərtlər: Bank xidmətlərinə dair Standart Şərtlər - 17.09.2026",
        ),
        (
            "terms-2023.pdf",
            "Standart şərtlər: Bank xidmətlərinə dair Standart Şərtlər - 01.10.2023",
        ),
        ("tariffs.pdf", "Tariflər: Fiziki şəxslər"),
    )
    assert latest_editions([investor_relations, documents]) == {
        CDN + "sh-2025.pdf",
        CDN + "terms-2026.pdf",  # superseded versions of the terms are left out
        CDN + "tariffs.pdf",
    }


def test_a_renamed_superseded_version_is_left_out() -> None:
    terms = _archive(
        "/standart-sertler-ve-melumatlandirma-formalari",
        ("t-2026.pdf", "Detallar: Standart şərtlər və məlumatlandırma formaları - 17.09.2026"),
        ("t-2023.pdf", "Detallar: Bank xidmətlərinə dair Standart Şərtlər - 01.10.2023"),
        ("t-2021.pdf", "Detallar: Bank xidmətlərinə dair Standart Şərtlər - 20.11.2021"),
    )
    assert latest_editions([terms]) == {CDN + "t-2026.pdf"}
