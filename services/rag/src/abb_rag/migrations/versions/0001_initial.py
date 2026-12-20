"""Snapshots, pages, and passages with dense and lexical search columns.

The embedding column has no ANN index on purpose: the first baseline is exact cosine search
(ARCHITECTURE.md, "Why pgvector?"). Add HNSW only after measuring corpus size and latency.

Revision ID: 0001
Revises:
Create Date: 2026-12-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql as pg

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "rag"
TIMESTAMP = sa.DateTime(timezone=True)


def upgrade() -> None:
    # Created by db/init as superuser locally; no-op when it already exists.
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.create_table(
        "datasets",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("checksum", sa.Text(), nullable=False),
        sa.Column("collected_at", TIMESTAMP),
        sa.Column("created_at", TIMESTAMP, nullable=False, server_default=sa.func.now()),
        sa.Column("published_at", TIMESTAMP),
        sa.Column("page_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("passage_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("parser_version", sa.Text(), nullable=False),
        sa.Column("chunker_version", sa.Text(), nullable=False),
        sa.Column("embedding_model", sa.Text(), nullable=False),
        sa.Column("embedding_dimensions", sa.Integer(), nullable=False),
        sa.Column("error", sa.Text()),
        sa.CheckConstraint("status IN ('indexing', 'ready', 'failed')", name="ck_datasets_status"),
        sa.CheckConstraint("source IN ('upload', 'refresh')", name="ck_datasets_source"),
        sa.CheckConstraint(
            "status <> 'ready' OR published_at IS NOT NULL", name="ck_datasets_ready_is_published"
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_datasets_status_published_at",
        "datasets",
        ["status", sa.text("published_at DESC")],
        schema=SCHEMA,
    )

    op.create_table(
        "pages",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "dataset_id",
            sa.Uuid(),
            sa.ForeignKey(f"{SCHEMA}.datasets.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("canonical_url", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("language", sa.Text(), nullable=False),
        sa.Column("collected_at", TIMESTAMP, nullable=False),
        sa.Column("content_hash", sa.Text(), nullable=False),
        sa.Column("blocks", pg.JSONB(), nullable=False),
        sa.UniqueConstraint(
            "dataset_id", "canonical_url", name="uq_pages_dataset_id_canonical_url"
        ),
        schema=SCHEMA,
    )

    op.create_table(
        "passages",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "dataset_id",
            sa.Uuid(),
            sa.ForeignKey(f"{SCHEMA}.datasets.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "page_id",
            sa.Uuid(),
            sa.ForeignKey(f"{SCHEMA}.pages.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("block_start", sa.Integer(), nullable=False),
        sa.Column("block_end", sa.Integer(), nullable=False),
        sa.Column(
            "heading_path", pg.ARRAY(sa.Text()), nullable=False, server_default=sa.text("'{}'")
        ),
        sa.Column("product_id", sa.Text()),
        sa.Column("passage_type", sa.Text(), nullable=False),
        sa.Column("display_text", sa.Text(), nullable=False),
        sa.Column("embedding_input", sa.Text(), nullable=False),
        sa.Column("embedding", Vector(1536)),
        sa.Column("lexical", pg.TSVECTOR()),
        sa.CheckConstraint(
            "passage_type IN ('prose', 'faq', 'table')", name="ck_passages_passage_type"
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_passages_dataset_id_product_id", "passages", ["dataset_id", "product_id"], schema=SCHEMA
    )
    op.create_index(
        "ix_passages_page_id_position", "passages", ["page_id", "position"], schema=SCHEMA
    )
    op.create_index(
        "ix_passages_lexical", "passages", ["lexical"], postgresql_using="gin", schema=SCHEMA
    )


def downgrade() -> None:
    op.drop_table("passages", schema=SCHEMA)
    op.drop_table("pages", schema=SCHEMA)
    op.drop_table("datasets", schema=SCHEMA)
