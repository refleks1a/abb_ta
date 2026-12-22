"""Shared helpers for the RAG integration tests: build an export, upload it, wait for it."""

import gzip
import time
from datetime import UTC, datetime
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import create_async_engine

from abb_contracts.export import (
    CrawlSummary,
    DatasetExport,
    Extraction,
    FaqBlock,
    HeadingBlock,
    Page,
    ServicePoint,
    ServicePointKind,
    Term,
    TermsBlock,
)
from abb_rag.embeddings import HashEmbedder
from abb_rag.models import Dataset

NOW = datetime(2026, 12, 20, tzinfo=UTC)


async def delete_test_snapshots(database_url: str) -> None:
    """Snapshots built here are published; left behind, they would become the default."""
    engine = create_async_engine(database_url)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                delete(Dataset).where(Dataset.embedding_model == HashEmbedder.model)
            )
    finally:
        await engine.dispose()


def export_payload(nonce: str, fee: str = "Kredit üzrə - 2,5% (min. 2 AZN)") -> bytes:
    card = Page(
        url="https://abb-bank.az/ferdi/kartlar/tamkart",
        canonical_url="https://abb-bank.az/ferdi/kartlar/tamkart",
        title=f"TamKart Classic {nonce}",
        language="az",
        collected_at=NOW,
        content_hash="sha256:1",
        extraction=Extraction.CMS,
        blocks=[
            HeadingBlock(level=2, text="Tariflər"),
            TermsBlock(caption="Tariflər", items=[Term(label="Komissiya", value=fee)]),
            HeadingBlock(level=2, text="FAQ"),
            FaqBlock(question="Kartı necə sifariş edim?", answer="ABB mobile tətbiqi ilə."),
        ],
    )
    atm = ServicePoint(
        id="atm:1",
        kind=ServicePointKind.ATM,
        language="az",
        name="ATM Gənclik Mall",
        address="Fətəli Xan Xoyski 14",
        latitude=40.4,
        longitude=49.85,
        features=["Cash-in"],
        source_url="https://abb-bank.az/atm",
    )
    export = DatasetExport(
        source="https://abb-bank.az",
        scraper_version="test",
        generated_at=NOW,
        pages=[card],
        service_points=[atm],
        crawl=CrawlSummary.of(NOW, NOW, [], []),
    )
    return export.model_dump_json().encode()


def cards_payload(nonce: str) -> bytes:
    """Two credit cards in Azerbaijani and English. Only Gold's pages state a cashback, and
    the commission is only on the Azerbaijani pages."""

    def page(slug: str, title: str, language: str, *tables: list[tuple[str, str]]) -> Page:
        prefix = "" if language == "az" else f"/{language}"
        url = f"https://abb-bank.az{prefix}/ferdi/kartlar/{slug}"
        tariffs = "Tariflər" if language == "az" else "Tariffs"
        blocks: list[Any] = []
        for number, table in enumerate(tables):
            if number:
                blocks.append(HeadingBlock(level=2, text=tariffs))
            items = [Term(label=label, value=value) for label, value in table]
            blocks.append(TermsBlock(caption=tariffs if number else None, items=items))
        return Page(
            url=url,
            canonical_url=url,
            title=title,
            language=language,
            collected_at=NOW,
            content_hash=f"sha256:{nonce}{slug}{language}",
            extraction=Extraction.CMS,
            blocks=blocks,
        )

    gold, platinum = "kredit-kartlari/tamkart-visa-gold", "kredit-kartlari/tamkart-visa-platinum"
    pages = [
        page("kredit-kartlari", f"Kredit kartları {nonce}", "az", [("Kartlar", "Gold, Platinum")]),
        page(
            gold,
            "TamKart Gold Kredit",
            "az",
            [("Xidmət haqqı", "30 AZN"), ("Keşbek", "5%-dək")],
            [("Komissiya", "2,5% (min. 2 AZN)")],
        ),
        page(gold, "TamKart Gold Credit", "en", [("Service fee", "30 AZN"), ("Cashback", "5%")]),
        page(
            platinum,
            "TamKart Platinum Kredit",
            "az",
            [("Xidmət haqqı", "100 AZN")],
            [("Komissiya", "2,5% (min. 2 AZN), Platinum")],
        ),
        page(platinum, "TamKart Platinum Credit", "en", [("Service fee", "100 AZN")]),
    ]
    export = DatasetExport(
        source="https://abb-bank.az",
        scraper_version="test",
        generated_at=NOW,
        pages=pages,
        service_points=[],
        crawl=CrawlSummary.of(NOW, NOW, [], []),
    )
    return export.model_dump_json().encode()


def places_payload(nonce: str) -> bytes:
    """ATMs in Xırdalan and Yasamal and a branch, in Azerbaijani and partly in English."""

    def spot(
        point_id: str, language: str, address: str, position: tuple[float, float], *labels: str
    ) -> ServicePoint:
        branch = point_id.startswith("branch")
        return ServicePoint(
            id=point_id,
            kind=ServicePointKind.BRANCH if branch else ServicePointKind.ATM,
            language=language,
            name=f"{point_id} {nonce}",
            address=address,
            latitude=position[0],
            longitude=position[1],
            features=list(labels),
            opening_hours=["Bazar ertəsi – Cümə: 09:00 - 17:00"] if branch else [],
            source_url="https://abb-bank.az/atm",
        )

    points = [
        spot("atm:1", "az", "Xırdalan şəh., H.Əliyev pr. 1", (40.450, 49.755), "Cash-in"),
        spot("atm:1", "en", "1 H.Aliyev ave., Khirdalan", (40.450, 49.755)),
        spot("atm:2", "az", "Xırdalan şəh., Nizami küç. 4", (40.456, 49.757)),
        spot("atm:3", "az", "Bakı, Yasamal r., 9", (40.380, 49.800), "Cash-in", "24/7"),
        spot("branch:1", "az", "Bakı, Yasamal r., 10", (40.381, 49.801)),
    ]
    export = DatasetExport(
        source="https://abb-bank.az",
        scraper_version="test",
        generated_at=NOW,
        pages=[],
        service_points=points,
        crawl=CrawlSummary.of(NOW, NOW, [], []),
    )
    return export.model_dump_json().encode()


def upload(client: TestClient, payload: bytes) -> tuple[int, dict[str, Any]]:
    response = client.post(
        "/v1/snapshots",
        content=gzip.compress(payload),
        headers={"Content-Type": "application/json", "Content-Encoding": "gzip"},
    )
    return response.status_code, response.json()


def wait_ready(client: TestClient, dataset_id: str) -> dict[str, Any]:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        body: dict[str, Any] = client.get(f"/v1/snapshots/{dataset_id}").json()
        if body["status"] != "indexing":
            return body
        time.sleep(0.05)
    raise AssertionError("indexing did not finish")
