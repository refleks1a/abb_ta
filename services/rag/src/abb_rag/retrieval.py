"""Retrieval over one snapshot.

- `nearest`: dense only, exact cosine search (the first baseline, kept for comparison).
- `hybrid`: the default. Dense and keyword search each rank passages within every
  language (Azerbaijani, English, Russian), so an English question still reaches facts
  that only the Azerbaijani pages state. The per-language lists are fused by reciprocal
  rank, copies of the same text are reduced to one (the copy in the question's language),
  and the Azerbaijani version of the top non-Azerbaijani hits joins the results, because
  the Azerbaijani pages are the most complete.
"""

import math
import operator
import re
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from functools import reduce
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import ColumnElement, case, func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from abb_contracts.chat import SavedPassage, Source
from abb_contracts.snapshots import PassageType, SnapshotStatus
from abb_rag import telemetry
from abb_rag.config import Settings
from abb_rag.embeddings import Embedder
from abb_rag.lexical import query_phrases, query_terms
from abb_rag.models import Dataset, Page, Passage

# The usual reciprocal-rank-fusion constant: rank 1 scores 1/61, rank 20 scores 1/80.
RRF_K = 60
SIBLING_LANGUAGE = "az"
LOOKUP_TERMS = 2  # a question of at most this many search terms is a lookup
_LANGUAGE_PREFIX = re.compile(r"^(https?://[^/]+)/(?:en|ru)(?=/|$)")


@dataclass(frozen=True)
class HybridConfig:
    """Tuned on the dev evaluation cases (see the decision log): every dev case is found
    with 30 to 60 candidates and weights 0.25 to 0.5; the defaults sit inside that range."""

    per_language: int = 40
    other_language_weight: float = 0.5
    sibling_hits: int = 2
    reserved_keyword_hits: int = 3

    @classmethod
    def of(cls, settings: Settings) -> "HybridConfig":
        return cls(
            per_language=settings.search_candidates_per_language,
            other_language_weight=settings.search_other_language_weight,
            sibling_hits=settings.search_sibling_hits,
            reserved_keyword_hits=settings.search_reserved_keyword_hits,
        )


async def ready_dataset(session: AsyncSession, dataset_id: UUID, embedder: Embedder) -> Dataset:
    """The snapshot, if it is ready and was embedded the way queries will be."""
    dataset = await session.get(Dataset, dataset_id)
    if dataset is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such snapshot.")
    if dataset.status == SnapshotStatus.RETIRED:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This conversation's data has been replaced by newer data. Its answers and sources "
            "stay; start a new conversation to ask more.",
        )
    if dataset.status != SnapshotStatus.READY:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Snapshot is {dataset.status}.")
    if (dataset.embedding_model, dataset.embedding_dimensions) != (
        embedder.model,
        embedder.dimensions,
    ):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Snapshot was embedded with {dataset.embedding_model}, not {embedder.model}.",
        )
    return dataset


async def nearest(
    session: AsyncSession,
    dataset_id: UUID,
    vector: list[float],
    limit: int,
    page_ids: Sequence[UUID] | None = None,
) -> list[Source]:
    """The `limit` passages closest to `vector`, numbered from 1 in rank order; only those
    of `page_ids` when given."""
    distance = Passage.embedding.cosine_distance(vector).label("distance")
    query = (
        select(Passage, Page, distance)
        .join(Page, Passage.page_id == Page.id)
        .where(Passage.dataset_id == dataset_id)
        .order_by(distance)
        .limit(limit)
    )
    if page_ids is not None:
        query = query.where(Passage.page_id.in_(page_ids))
    rows = (await session.execute(query)).all()
    return [
        as_source(passage, page, number, 1.0 - float(cosine_distance))
        for number, (passage, page, cosine_distance) in enumerate(rows, 1)
    ]


async def hybrid(
    session: AsyncSession,
    dataset_id: UUID,
    question: str,
    vector: list[float],
    limit: int,
    language: str,
    config: HybridConfig,
) -> list[Source]:
    """The `limit` best passages for `question` in `language`, plus up to
    `config.sibling_hits` Azerbaijani versions of top hits, numbered from 1."""
    with telemetry.scope("search.keyword"):
        by_keyword = await _keyword_ranks(session, dataset_id, question, config.per_language)
    with telemetry.scope("search.dense"):
        by_meaning = await _dense_ranks(session, dataset_id, vector, config.per_language)
    ranked = [*by_meaning, *by_keyword]
    scores: dict[UUID, float] = defaultdict(float)
    native: set[UUID] = set()
    for passage_id, passage_language, rank in ranked:
        weight = 1.0 if passage_language == language else config.other_language_weight
        scores[passage_id] += weight / (RRF_K + rank)
        if passage_language == language:
            native.add(passage_id)
    # Each language has its own first place; on a tie, the question's language goes first.
    candidates = sorted(scores, key=lambda id_: (scores[id_], id_ in native), reverse=True)
    places = min(config.reserved_keyword_hits, limit // 2)
    reserved = [
        id_ for id_, found_in, rank in by_keyword if found_in == language and rank <= places
    ]
    candidates = list(dict.fromkeys([*candidates[: limit * 4], *reserved]))
    rows = await _load(session, candidates)
    chosen = _distinct([rows[id_] for id_ in candidates if id_ in rows], scores, language)
    kept_texts = {same_text(rows[id_][0].display_text) for id_ in reserved if id_ in rows}
    chosen = _with_reserved(chosen, kept_texts, limit, len(query_terms(question)) <= LOOKUP_TERMS)
    chosen = await _with_siblings(session, dataset_id, chosen, config.sibling_hits)
    return [
        as_source(passage, page, number, score)
        for number, (passage, page, score) in enumerate(chosen, 1)
    ]


async def _dense_ranks(
    session: AsyncSession, dataset_id: UUID, vector: list[float], per_language: int
) -> list[tuple[UUID, str, int]]:
    """Each language's `per_language` passages closest to `vector`, with their rank."""
    inner = (
        select(
            Passage.id.label("id"),
            Page.language.label("language"),
            Passage.embedding.cosine_distance(vector).label("distance"),
        )
        .join(Page, Passage.page_id == Page.id)
        .where(Passage.dataset_id == dataset_id)
        .subquery()
    )
    rank = func.row_number().over(partition_by=inner.c.language, order_by=inner.c.distance)
    ranked = select(inner.c.id, inner.c.language, rank.label("rank")).subquery()
    rows = await session.execute(select(ranked).where(ranked.c.rank <= per_language))
    return [(row.id, row.language, row.rank) for row in rows]


async def _keyword_ranks(
    session: AsyncSession, dataset_id: UUID, question: str, per_language: int
) -> list[tuple[UUID, str, int]]:
    """Each language's `per_language` best keyword matches, with their rank.

    PostgreSQL's ranking ignores how common a word is. Each term's match is therefore
    weighted by its rarity in this snapshot (the BM25 inverse document frequency), and
    terms that match nothing are dropped. Adjacent question words matched as a phrase
    count again, at the phrase's own rarity: "baş ofis" is in 46 passages, "baş" in 1,694.
    """
    terms, phrases = query_terms(question), query_phrases(question)
    if not terms:
        return []
    texts = [*terms, *phrases]
    queries = [func.to_tsquery("simple", text) for text in texts]
    counts = [
        select(func.count())
        .where(Passage.dataset_id == dataset_id, Passage.lexical.bool_op("@@")(query))
        .scalar_subquery()
        for query in queries
    ]
    total = select(Dataset.passage_count).where(Dataset.id == dataset_id).scalar_subquery()
    row = (await session.execute(select(total, *counts))).one()
    passages, frequencies = int(row[0] or 0), [int(value) for value in row[1:]]
    weighted = [
        (text, query, math.log(1 + (passages - df + 0.5) / (df + 0.5)))
        for text, query, df in zip(texts, queries, frequencies, strict=True)
        if df > 0
    ]
    matched_terms = [text for text, _, _ in weighted if text in terms]
    if not matched_terms:
        return []
    any_term = func.to_tsquery("simple", " | ".join(matched_terms))
    # Normalization 1 divides by 1 + log(length), so long passages do not win by size.
    # ts_rank does not check that a phrase's words are adjacent, so the match is tested.
    parts: list[ColumnElement[float]] = [
        func.ts_rank(Passage.lexical, query, 1) * weight
        if text in terms
        else case(
            (Passage.lexical.bool_op("@@")(query), func.ts_rank(Passage.lexical, query, 1)),
            else_=0.0,
        )
        * weight
        for text, query, weight in weighted
    ]
    inner = (
        select(
            Passage.id.label("id"),
            Page.language.label("language"),
            reduce(operator.add, parts).label("score"),
        )
        .join(Page, Passage.page_id == Page.id)
        .where(Passage.dataset_id == dataset_id, Passage.lexical.bool_op("@@")(any_term))
        .subquery()
    )
    rank = func.row_number().over(partition_by=inner.c.language, order_by=inner.c.score.desc())
    ranked = select(inner.c.id, inner.c.language, rank.label("rank")).subquery()
    rows = await session.execute(select(ranked).where(ranked.c.rank <= per_language))
    return [(row.id, row.language, row.rank) for row in rows]


async def _load(session: AsyncSession, ids: Sequence[UUID]) -> dict[UUID, tuple[Passage, Page]]:
    if not ids:
        return {}
    rows = await session.execute(
        select(Passage, Page).join(Page, Passage.page_id == Page.id).where(Passage.id.in_(ids))
    )
    return {passage.id: (passage, page) for passage, page in rows}


def same_text(text: str) -> str:
    """What makes two passages copies of each other: their words, not spacing or case."""
    return " ".join(text.split()).casefold()


def _distinct(
    rows: list[tuple[Passage, Page]], scores: dict[UUID, float], language: str
) -> list[tuple[Passage, Page, float]]:
    """One passage per text, best first. 10% of passages repeat another's text, often
    Azerbaijani text served again under an English or Russian address; the copy in the
    question's language is kept, at the best score of its copies."""
    groups: dict[str, list[tuple[Passage, Page]]] = {}
    for passage, page in rows:
        groups.setdefault(same_text(passage.display_text), []).append((passage, page))
    chosen = []
    for copies in groups.values():
        best = max(scores[passage.id] for passage, _ in copies)
        passage, page = next(((p, pg) for p, pg in copies if pg.language == language), copies[0])
        chosen.append((passage, page, best))
    return sorted(chosen, key=lambda item: (item[2], item[1].language == language), reverse=True)


def _with_reserved(
    ranked: list[tuple[Passage, Page, float]], texts: set[str], limit: int, lookup: bool
) -> list[tuple[Passage, Page, float]]:
    """The top `limit`, in which the passages with `texts` always have a place; they come
    first in a short `lookup`. Fusion rewards what both searches find, and two words such as
    "SWIFT kodu" say too little for the dense one: it ranks the bank's details below 400th."""
    reserved = [item for item in ranked if same_text(item[0].display_text) in texts]
    others = [item for item in ranked if same_text(item[0].display_text) not in texts]
    others = others[: limit - len(reserved)]
    if lookup:
        return [*reserved, *others]
    order = {item[0].id: index for index, item in enumerate(ranked)}
    return sorted([*reserved, *others], key=lambda item: order[item[0].id])


def azerbaijani_url(url: str) -> str | None:
    """The Azerbaijani address of an English or Russian page; None for an Azerbaijani one."""
    swapped = _LANGUAGE_PREFIX.sub(r"\1", url)
    return swapped if swapped != url else None


async def _with_siblings(
    session: AsyncSession,
    dataset_id: UUID,
    chosen: list[tuple[Passage, Page, float]],
    hits: int,
) -> list[tuple[Passage, Page, float]]:
    """Insert, after each of the top `hits` non-Azerbaijani results, the passage at the
    same position on the page's Azerbaijani version. Language versions of a page share
    their structure, so the same position is the same section."""
    wanted = {
        (url, passage.position): index
        for index, (passage, page, _) in enumerate(chosen)
        if page.language != SIBLING_LANGUAGE and (url := azerbaijani_url(page.url))
    }
    wanted = dict(list(wanted.items())[:hits])
    if not wanted:
        return chosen
    rows = await session.execute(
        select(Passage, Page)
        .join(Page, Passage.page_id == Page.id)
        .where(
            Passage.dataset_id == dataset_id,
            Page.language == SIBLING_LANGUAGE,
            tuple_(Page.url, Passage.position).in_(list(wanted)),
        )
    )
    present = {passage.id for passage, _, _ in chosen}
    texts = {same_text(passage.display_text) for passage, _, _ in chosen}
    after: dict[int, tuple[Passage, Page, float]] = {}
    for passage, page in rows:
        index = wanted[(page.url, passage.position)]
        if passage.id in present or same_text(passage.display_text) in texts:
            continue
        after[index] = (passage, page, chosen[index][2])
    result: list[tuple[Passage, Page, float]] = []
    for index, item in enumerate(chosen):
        result.append(item)
        if index in after:
            result.append(after[index])
    return result


async def saved_passage(session: AsyncSession, passage_id: UUID) -> SavedPassage | None:
    row = (
        await session.execute(
            select(Passage, Page)
            .join(Page, Passage.page_id == Page.id)
            .where(Passage.id == passage_id)
        )
    ).first()
    return saved(*row) if row else None


def merged(sources: Sequence[Source], more: Sequence[Source]) -> list[Source]:
    """`sources`, then those of `more` whose passage and text are new, numbered on."""
    result = list(sources)
    passages = {source.passage_id for source in result}
    texts = {same_text(source.text) for source in result}
    for source in more:
        if source.passage_id in passages or same_text(source.text) in texts:
            continue
        passages.add(source.passage_id)
        texts.add(same_text(source.text))
        result.append(source.model_copy(update={"number": len(result) + 1}))
    return result


def as_source(passage: Passage, page: Page, number: int, score: float) -> Source:
    return Source(**saved(passage, page).model_dump(), number=number, score=score)


def saved(passage: Passage, page: Page) -> SavedPassage:
    return SavedPassage(
        passage_id=passage.id,
        dataset_id=passage.dataset_id,
        passage_type=PassageType(passage.passage_type),
        heading_path=list(passage.heading_path),
        text=passage.display_text,
        page_url=page.url,
        page_title=page.title,
        language=page.language,
        collected_at=page.collected_at,
    )
