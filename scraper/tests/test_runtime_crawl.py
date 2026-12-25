"""A crawl against a mock site that loads branches, ATMs and cashback data at runtime and
links a tariff PDF: runtime data lands where the page shows it, service points carry
coordinates, and the PDF becomes a page of its own."""

import json
from pathlib import Path

import httpx

from abb_contracts.export import (
    Extraction,
    ServicePointKind,
    TableBlock,
    TermsBlock,
    UrlOutcome,
)
from abb_scraper.crawl import CrawlConfig, crawl
from abb_scraper.documents import DocumentConfig

BASE = "https://abb-bank.az"
PDF = (Path(__file__).parent / "fixtures" / "travel-card-tariffs-en.pdf").read_bytes()
PDF_URL = "https://cdn.abb-bank.az/Travel_Card_tariffs_EN_17_06_2026_322ffc7f46.pdf"
ARCHIVE_PDF = "https://cdn.abb-bank.az/Maliyye_veziyyeti_2026_Q3_abcdef0123.pdf"
OLDER_ARCHIVE_PDF = "https://cdn.abb-bank.az/Maliyye_veziyyeti_2026_Q2_abcdef0123.pdf"
ACTION_IDS = {"getBranches": "40" + "a" * 40, "getBranchFilters": "00" + "b" * 40}
CHUNK = "".join(
    f'let x=(0,v.createServerReference)("{action_id}",v.callServer,void 0,'
    f'v.findSourceMapURL,"{name}");'
    for name, action_id in ACTION_IDS.items()
)
BRANCHES = [
    {
        "documentId": "zaq",
        "title": "Zaqatala filialı",
        "address": "Zaqatala, Vidadi küçəsi 28a",
        "director": "A Person",
        "coordinates": {"lat": 41.6288793, "lng": 46.6413267},
        "work_time": [{"id": 1, "text": "Bazar ertəsi – Cümə: 09:00-17:00"}],
        "phone_numbers": [{"id": 2, "text": "(+994 12) 493 00 91"}, {"id": 3, "text": " 937"}],
        "emails": [],
        "subways": [],
        "branch_code": 269,
    }
]
ATMS = {
    "data": [
        {"extId": "363", "name": "ATM CNV XIRDALAN", "address": "Xırdalan ş.",
         "location": {"lat": 40.4467, "lon": 49.7746}, "atmCashIn": True, "fullDay": True,
         "workOnWeekend": None, "workingTime": None, "phone": ", "},
        {"extId": "363", "name": "ATM CNV XIRDALAN (copy)", "address": "Xırdalan ş.",
         "location": {"lat": 40.4467, "lon": 49.7746}, "atmCashIn": True},
    ],
    "message": "ok",
}  # fmt: skip
CASHBACK = [
    {
        "name": "Partnyor",
        "categories": [
            {"title": "Zara (Nərgiz Mall)", "subtitle": "Yalnız ABB kartlarında", "rate": 2,
             "info": {"title": "Limit: 30 AZN", "subtitle": "Limitdən sonra 0.5%"}},
        ],
    }
]  # fmt: skip
ENTRY = {
    "slug": "faydali-kesbek",
    "url": "ferdi/kesbek/faydali-kesbek",
    "title": "Faydalı keşbek",
    "sections": [
        {"__component": "ui-sections.cashback-categories", "id": 7, "title": "Kateqoriyalar"},
        {"__component": "ui-sections.mystery-widget", "id": 8},
        {
            "__component": "ui-sections.spain",
            "id": 9,
            "title": "Tariflər",
            "body": f'<p><a href="{PDF_URL}">View all tariffs</a></p>',
        },
    ],
}  # fmt: skip


ARCHIVE_ENTRY = {
    "slug": "hesabatlar",
    "url": "haqqimizda/hesabatlar",
    "title": "Hesabatlar",
    "sections": [
        {
            "__component": "ui-sections.business-account",
            "id": 10,
            "tab_contents": [
                {
                    "trigger": [{"title": "Maliyyə vəziyyəti"}],
                    "content": [
                        {
                            "files": {
                                "cards": [
                                    {
                                        "title": "2026-cı il, III rüb üzrə",
                                        "document": {"url": ARCHIVE_PDF, "ext": ".pdf",
                                                     "mime": "application/pdf"},
                                    },
                                    {
                                        "title": "2026-cı il, II rüb üzrə",
                                        "document": {"url": OLDER_ARCHIVE_PDF, "ext": ".pdf",
                                                     "mime": "application/pdf"},
                                    },
                                ]
                            }
                        }
                    ],
                }
            ],
        },
    ],
}  # fmt: skip


def _page_html(entry: object) -> str:
    row = f"1:{json.dumps(entry, ensure_ascii=False)}\n"
    push = json.dumps([1, row], ensure_ascii=False)
    return f"<html><body><script>self.__next_f.push({push})</script></body></html>"


def _flight(value: object) -> str:
    return '0:{"a":"$@1","f":"","b":"x"}\n1:' + json.dumps(value, ensure_ascii=False) + "\n"


def handler(request: httpx.Request) -> httpx.Response:
    path, method = request.url.path, request.method
    if path == "/robots.txt":
        return httpx.Response(200, text="User-agent: *\nDisallow:\n")
    if method == "POST":
        action = request.headers["next-action"]
        args = json.loads(request.content)
        if action == ACTION_IDS["getBranchFilters"]:
            value: object = {"data": [{"key": "safe_box", "title": "Seyf olan filiallar"}]}
        elif args == ["safe_box"]:
            value = BRANCHES
        else:
            value = BRANCHES
        return httpx.Response(
            200, text=_flight(value), headers={"content-type": "text/x-component"}
        )
    if path == "/":
        return httpx.Response(
            200,
            text='<html><script src="/_next/static/chunks/app.js"></script></html>',
            headers={"content-type": "text/html"},
        )
    if path == "/_next/static/chunks/app.js":
        return httpx.Response(200, text=CHUNK)
    if path == "/web-api/service-network/atm":
        return httpx.Response(200, json=ATMS)
    if path == "/web-api/cashback-categories":
        return httpx.Response(200, json=CASHBACK)
    if path.startswith("/web-api/"):
        return httpx.Response(404, json={"message": "not found"})
    if request.url.host == "cdn.abb-bank.az":
        body = _text_pdf(f"Statement of financial position {path}") if "Maliyye" in path else PDF
        return httpx.Response(200, content=body, headers={"content-type": "application/pdf"})
    entry = ARCHIVE_ENTRY if path == "/haqqimizda/hesabatlar" else ENTRY
    return httpx.Response(200, text=_page_html(entry), headers={"content-type": "text/html"})


def _text_pdf(text: str) -> bytes:
    """A one-page PDF with a line of ASCII text."""
    stream = f"BT /F1 11 Tf 40 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R"
        b" /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        xref,
    )
    return bytes(out)


def _cached(directory: Path) -> list[Path]:
    return list(directory.iterdir())


async def test_runtime_data_documents_and_service_points(tmp_path: Path) -> None:
    config = CrawlConfig(
        languages=frozenset({"az"}),
        delay_seconds=0,
        documents=DocumentConfig(cache_dir=tmp_path, delay_seconds=0),
    )
    page_url = f"{BASE}/ferdi/kesbek/faydali-kesbek"
    archive_url = f"{BASE}/haqqimizda/hesabatlar"
    export, report = await crawl(
        config, urls=[page_url, archive_url], transport=httpx.MockTransport(handler)
    )

    page = next(p for p in export.pages if p.url == page_url)
    cashback = next(b for b in page.blocks if isinstance(b, TermsBlock))
    assert cashback.caption == "Partnyor"
    assert cashback.items[0].label == "Zara (Nərgiz Mall)"
    assert cashback.items[0].value == (
        "2%; Yalnız ABB kartlarında; Limit: 30 AZN; Limitdən sonra 0.5%"
    )
    assert cashback.source is not None
    assert cashback.source.component == "ui-sections.cashback-categories"
    # Archive PDFs are recorded with their tab as context; only the latest is extracted.
    archive = next(p for p in export.pages if p.url == archive_url)
    titles = {d.url: d.title for d in archive.linked_documents}
    assert titles[ARCHIVE_PDF] == "Maliyyə vəziyyəti: 2026-cı il, III rüb üzrə"
    # A placeholder nothing renders is counted, so missing runtime content is visible.
    assert export.crawl.empty_components == {"ui-sections.mystery-widget": 1}

    document = next(p for p in export.pages if p.url == PDF_URL)
    assert document.extraction is Extraction.DOCUMENT
    assert document.language == "en"
    assert document.title == "Travel Card tariffs EN 17 06 2026"
    assert any(isinstance(b, TableBlock) for b in document.blocks)

    branch = next(p for p in export.service_points if p.kind is ServicePointKind.BRANCH)
    assert branch.features == ["Seyf olan filiallar"]
    assert branch.phones == ["(+994 12) 493 00 91", "937"]
    assert "A Person" not in branch.model_dump_json()  # staff names are not exported
    atms = [p for p in export.service_points if p.kind is ServicePointKind.ATM]
    assert len(atms) == 1  # the same machine listed twice is kept once
    assert atms[0].features == ["Cash-in", "24/7"]
    assert atms[0].phones == []  # ", " is a placeholder, not a number
    assert (atms[0].latitude, atms[0].longitude) == (40.4467, 49.7746)

    outcomes = {entry.url: (entry.outcome, entry.reason) for entry in report.urls}
    assert outcomes[ARCHIVE_PDF] == (UrlOutcome.EXTRACTED, None)
    assert outcomes[OLDER_ARCHIVE_PDF] == (
        UrlOutcome.SKIPPED,
        "older or discontinued edition of a periodic report",
    )
    latest = next(p for p in export.pages if p.url == ARCHIVE_PDF)
    assert latest.title == "Maliyyə vəziyyəti: 2026-cı il, III rüb üzrə"
    assert outcomes[PDF_URL] == (UrlOutcome.EXTRACTED, None)
    assert outcomes[f"{BASE}/ [server action getAwards]"] == (
        UrlOutcome.FAILED,
        "server action not found in site scripts",
    )
    assert _cached(tmp_path), "downloaded PDFs are cached"


async def test_runtime_lists_in_a_new_shape_do_not_end_the_crawl() -> None:
    def changed(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "POST":
            filters = request.headers["next-action"] == ACTION_IDS["getBranchFilters"]
            value: object = {"data": ["safe_box"]} if filters else {"items": BRANCHES}
            headers = {"content-type": "text/x-component"}
            return httpx.Response(200, text=_flight(value), headers=headers)
        if path == "/web-api/faydali-club/categories":
            return httpx.Response(200, json=["all", {"id": "mall", "name": "Mall"}])
        if path.startswith("/web-api/faydali-club/partners/"):
            return httpx.Response(200, json={"totalPages": "one", "content": ["Zara"]})
        return handler(request)

    config = CrawlConfig(languages=frozenset({"az"}), delay_seconds=0, documents=None)
    page_url = f"{BASE}/ferdi/kesbek/faydali-kesbek"
    export, _ = await crawl(config, urls=[page_url], transport=httpx.MockTransport(changed))
    assert [page.url for page in export.pages] == [page_url]
    assert {point.kind for point in export.service_points} == {ServicePointKind.ATM}
