"""Hybrid search against the Compose PostgreSQL: keyword terms reach word forms the
embedding misses, an English question reaches the Azerbaijani version of its hit, and
copies of one text appear once, in the question's language."""

import asyncio
import os
from collections.abc import Iterator
from typing import Any
from uuid import uuid4

import pytest
from alembic import command
from fastapi.testclient import TestClient
from rag_test_support import NOW, delete_test_snapshots, upload, wait_ready
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from abb_contracts.export import (
    CrawlSummary,
    DatasetExport,
    Extraction,
    FaqBlock,
    HeadingBlock,
    Page,
    Term,
    TermsBlock,
)
from abb_rag.config import Settings
from abb_rag.embeddings import HashEmbedder
from abb_rag.main import create_app
from abb_rag.migrate import alembic_config

DATABASE_URL = os.environ.get("RAG_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not DATABASE_URL, reason="RAG_TEST_DATABASE_URL is not set"),
]

SITE = "https://abb-bank.az"


def _page(path: str, language: str, title: str, blocks: list[Any]) -> Page:
    prefix = "" if language == "az" else f"/{language}"
    return Page(
        url=f"{SITE}{prefix}{path}",
        canonical_url=f"{SITE}{prefix}{path}",
        title=title,
        language=language,
        collected_at=NOW,
        content_hash=f"sha256:{uuid4().hex}",
        extraction=Extraction.CMS,
        blocks=blocks,
    )


def _export(nonce: str) -> bytes:
    faq = FaqBlock(question="Kartı necə sifariş edim?", answer="ABB mobile tətbiqi ilə.")
    pages = [
        _page(
            "/haqqimizda/rekvizitler",
            "az",
            "Rekvizitlər",
            [
                HeadingBlock(level=2, text="Detallar"),
                TermsBlock(
                    caption="Detallar",
                    items=[
                        Term(label="SWIFT kodu", value="IBAZAZ2X"),
                        Term(label="Baş ofis", value="Nizami küçəsi 67, Bakı"),
                        Term(label="VÖEN", value="9900001881"),
                    ],
                ),
            ],
        ),
        _page(
            "/kartlar/tamkart",
            "az",
            "TamKart Classic",
            [
                HeadingBlock(level=2, text="Tariflər"),
                TermsBlock(
                    caption="Tariflər",
                    items=[Term(label="Nağdlaşdırma", value="2,5%; debet: 3 000 AZN-dək pulsuz")],
                ),
            ],
        ),
        _page(
            "/kartlar/tamkart",
            "en",
            "TamKart Classic",
            [
                HeadingBlock(level=2, text="Tariffs"),
                TermsBlock(caption="Tariffs", items=[Term(label="Commission", value="From 2.5%")]),
            ],
        ),
        # The same Azerbaijani text served under both addresses, as the site does.
        _page("/sual-cavab", "az", "Sual-cavab", [HeadingBlock(level=2, text="FAQ"), faq]),
        _page("/sual-cavab", "en", "Sual-cavab", [HeadingBlock(level=2, text="FAQ"), faq]),
        _page("/xeberler", "az", f"Xəbərlər {nonce}", [HeadingBlock(level=2, text="Yeni")]),
    ]
    export = DatasetExport(
        source=SITE,
        scraper_version="test",
        generated_at=NOW,
        pages=pages,
        service_points=[],
        crawl=CrawlSummary.of(NOW, NOW, [], []),
    )
    return export.model_dump_json().encode()


@pytest.fixture(scope="module")
def client() -> Iterator[TestClient]:
    assert DATABASE_URL
    command.upgrade(alembic_config(DATABASE_URL), "head")
    app = create_app(Settings(database_url=DATABASE_URL), embedder=HashEmbedder(1536))
    with TestClient(app) as test_client:
        yield test_client
    asyncio.run(delete_test_snapshots(DATABASE_URL))


@pytest.fixture(scope="module")
def dataset_id(client: TestClient) -> str:
    _, created = upload(client, _export(uuid4().hex))
    ready = wait_ready(client, created["dataset_id"])
    assert ready["status"] == "ready", ready
    return str(ready["dataset_id"])


def _search(
    client: TestClient, dataset_id: str, query: str, mode: str = "hybrid", limit: int = 5
) -> Any:
    body = {"query": query, "dataset_id": dataset_id, "limit": limit, "mode": mode}
    response = client.post("/v1/search", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def test_keyword_terms_reach_word_forms_the_embedding_misses(
    client: TestClient, dataset_id: str
) -> None:
    # "ofisi" and "kodunu" never appear; the passage says "ofis" and "kodu".
    for question, fact in [
        ("Bankın ofisi haradadır?", "Nizami küçəsi 67"),
        ("SWIFT kodunu deyin", "IBAZAZ2X"),
    ]:
        body = _search(client, dataset_id, question)
        assert body["mode"] == "hybrid"
        assert fact in body["hits"][0]["text"], (question, body["hits"][0])


async def _title_words(dataset_id: str, fragment: str) -> set[str]:
    """The words indexed at weight A in the passage of this snapshot holding `fragment`."""
    assert DATABASE_URL
    engine = create_async_engine(DATABASE_URL)
    try:
        async with engine.connect() as connection:
            words = await connection.scalar(
                text(
                    "SELECT array_agg(word) FROM rag.passages p, unnest(p.lexical) AS u(word, "
                    "positions, weights) WHERE p.dataset_id = :dataset AND strpos("
                    "p.display_text, :fragment) > 0 AND 'A' = ANY(weights::text[])"
                ),
                {"dataset": dataset_id, "fragment": fragment},
            )
    finally:
        await engine.dispose()
    return set(words or [])


def test_words_typed_without_azerbaijani_letters_find_their_passage(
    client: TestClient, dataset_id: str
) -> None:
    for question in ("Bankın VÖEN-i nədir?", "Bankin VOEN-i nedir?", "voen nedir"):
        top = _search(client, dataset_id, question)["hits"][0]
        assert "9900001881" in top["text"], question


def test_the_index_migration_goes_back_and_forth(dataset_id: str) -> None:
    """Both ways give what the code of that revision expects."""
    assert DATABASE_URL
    config = alembic_config(DATABASE_URL)

    async def found(word: str) -> bool:
        engine = create_async_engine(DATABASE_URL or "")
        async with engine.connect() as connection:
            query = text(
                "SELECT count(*) FROM rag.passages WHERE dataset_id = :id"
                " AND lexical @@ to_tsquery('simple', :word)"
            )
            count = await connection.scalar(query, {"id": dataset_id, "word": word})
        await engine.dispose()
        return bool(count)

    def both() -> tuple[bool, bool]:
        return asyncio.run(found("vöen")), asyncio.run(found("voen"))

    assert both() == (False, True)
    command.downgrade(config, "0004")
    try:
        assert both() == (True, False)
    finally:
        command.upgrade(config, "head")
    assert both() == (False, True)


def test_row_labels_and_faq_questions_are_indexed_like_headings(dataset_id: str) -> None:
    # "VÖEN" labelling the bank's row outranks "VÖEN" mentioned in passing. Words are
    # indexed without Azerbaijani's own letters.
    details = asyncio.run(_title_words(dataset_id, "IBAZAZ2X"))
    assert {"rekvizitler", "detallar", "swift", "kodu", "bas", "ofis", "voen"} <= details
    assert not {"ibazaz2x", "nizami", "9900001881"} & details
    faq = asyncio.run(_title_words(dataset_id, "ABB mobile tətbiqi"))
    assert {"karti", "nece", "sifaris", "edim"} <= faq
    assert not {"mobile", "tetbiqi"} & faq


def test_an_english_hit_brings_its_azerbaijani_version(client: TestClient, dataset_id: str) -> None:
    # One result asked for: the English tariff, then the same section of the Azerbaijani
    # page, which says more.
    english, sibling = _search(client, dataset_id, "TamKart Classic commission", limit=1)["hits"]
    assert "From 2.5%" in english["text"]
    assert english["language"] == "en"
    assert sibling["language"] == "az"
    assert sibling["page_url"] == f"{SITE}/kartlar/tamkart"
    assert "3 000 AZN-dək pulsuz" in sibling["text"]


def test_an_azerbaijani_question_puts_azerbaijani_first_on_a_tie(
    client: TestClient, dataset_id: str
) -> None:
    hits = _search(client, dataset_id, "TamKart Classic tarifləri", limit=1)["hits"]
    assert [hit["language"] for hit in hits] == ["az"]


def test_copies_of_one_text_appear_once_in_the_questions_language(
    client: TestClient, dataset_id: str
) -> None:
    hits = _search(client, dataset_id, "Kartı necə sifariş edim?")["hits"]
    copies = [hit for hit in hits if "ABB mobile tətbiqi" in hit["text"]]
    assert [hit["page_url"] for hit in copies] == [f"{SITE}/sual-cavab"]


def test_dense_mode_is_kept_for_comparison(client: TestClient, dataset_id: str) -> None:
    body = _search(client, dataset_id, "TamKart Classic commission", mode="dense")
    assert body["mode"] == "dense"
    assert all(-1.0 <= hit["score"] <= 1.0 for hit in body["hits"])
    # Dense search keeps both copies of the repeated text.
    body = _search(client, dataset_id, "Kartı necə sifariş edim?", mode="dense")
    copies = [hit for hit in body["hits"] if "ABB mobile tətbiqi" in hit["text"]]
    assert len(copies) == 2
