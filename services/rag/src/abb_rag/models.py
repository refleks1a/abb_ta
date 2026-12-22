"""Tables in the `rag` schema. The RAG service is the only writer.

A dataset is one indexed snapshot of the ABB corpus. Pages keep their structured source
blocks; passages are the searchable units with their embedding and lexical vector; service
points are the structured branch and ATM records that distance questions query.
"""

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from pgvector.sqlalchemy import Vector
from sqlalchemy import DateTime, Double, ForeignKey, MetaData, Text, func
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

SCHEMA = "rag"
EMBEDDING_DIMENSIONS = 1536

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(schema=SCHEMA, naming_convention=NAMING_CONVENTION)
    type_annotation_map = {datetime: DateTime(timezone=True)}  # noqa: RUF012


class Dataset(Base):
    """One snapshot and the ingestion run that built it."""

    __tablename__ = "datasets"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    status: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(Text)
    checksum: Mapped[str] = mapped_column(Text)
    collected_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    published_at: Mapped[datetime | None]
    page_count: Mapped[int] = mapped_column(default=0)
    passage_count: Mapped[int] = mapped_column(default=0)
    embedded_count: Mapped[int] = mapped_column(default=0)
    parser_version: Mapped[str] = mapped_column(Text)
    chunker_version: Mapped[str] = mapped_column(Text)
    embedding_model: Mapped[str] = mapped_column(Text)
    embedding_dimensions: Mapped[int]
    error: Mapped[str | None] = mapped_column(Text)


class Export(Base):
    """The uploaded or crawled file a snapshot was built from, gzipped, so another browser
    can take it over."""

    __tablename__ = "exports"

    dataset_id: Mapped[UUID] = mapped_column(
        ForeignKey("datasets.id", ondelete="CASCADE"), primary_key=True
    )
    gzip: Mapped[bytes]
    size_bytes: Mapped[int]


class Refresh(Base):
    """A crawl of the bank's site that becomes a snapshot. `seen_at` is when the worker last
    reported."""

    __tablename__ = "refresh_jobs"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    stage: Mapped[str] = mapped_column(Text)
    step: Mapped[str | None] = mapped_column(Text)
    done: Mapped[int] = mapped_column(default=0)
    total: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    seen_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    dataset_id: Mapped[UUID | None] = mapped_column(ForeignKey("datasets.id", ondelete="SET NULL"))
    error: Mapped[str | None] = mapped_column(Text)


class Page(Base):
    __tablename__ = "pages"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    dataset_id: Mapped[UUID] = mapped_column(ForeignKey("datasets.id", ondelete="CASCADE"))
    url: Mapped[str] = mapped_column(Text)
    canonical_url: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text)
    language: Mapped[str] = mapped_column(Text)
    collected_at: Mapped[datetime]
    content_hash: Mapped[str] = mapped_column(Text)
    blocks: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)


class ServicePoint(Base):
    """A branch, department, ATM, payment terminal, or office abroad, in one language."""

    __tablename__ = "service_points"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    dataset_id: Mapped[UUID] = mapped_column(ForeignKey("datasets.id", ondelete="CASCADE"))
    point_id: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)
    language: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    address: Mapped[str | None] = mapped_column(Text)
    latitude: Mapped[float | None] = mapped_column(Double)
    longitude: Mapped[float | None] = mapped_column(Double)
    opening_hours: Mapped[list[str]] = mapped_column(ARRAY(Text))
    phones: Mapped[list[str]] = mapped_column(ARRAY(Text))
    emails: Mapped[list[str]] = mapped_column(ARRAY(Text))
    metro_stations: Mapped[list[str]] = mapped_column(ARRAY(Text))
    features: Mapped[list[str]] = mapped_column(ARRAY(Text))
    branch_code: Mapped[int | None]
    source_url: Mapped[str] = mapped_column(Text)


class Passage(Base):
    __tablename__ = "passages"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    dataset_id: Mapped[UUID] = mapped_column(ForeignKey("datasets.id", ondelete="CASCADE"))
    page_id: Mapped[UUID] = mapped_column(ForeignKey("pages.id", ondelete="CASCADE"))
    service_point_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("service_points.id", ondelete="CASCADE")
    )
    position: Mapped[int]
    block_start: Mapped[int]
    block_end: Mapped[int]
    heading_path: Mapped[list[str]] = mapped_column(ARRAY(Text))
    product_id: Mapped[str | None] = mapped_column(Text)
    passage_type: Mapped[str] = mapped_column(Text)
    display_text: Mapped[str] = mapped_column(Text)
    embedding_input: Mapped[str] = mapped_column(Text)
    embedding_key: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBEDDING_DIMENSIONS))
    lexical: Mapped[str | None] = mapped_column(TSVECTOR)
    cited: Mapped[bool] = mapped_column(default=False)  # by an answer; outlives its snapshot
