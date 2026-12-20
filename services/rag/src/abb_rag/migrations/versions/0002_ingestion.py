"""Indexing progress, embedding reuse, and service points.

- `datasets.embedded_count` reports progress while a snapshot is indexing.
- `passages.embedding_key` hashes model, dimensions, and input, so a re-index reuses the
  vectors of unchanged passages from any earlier snapshot.
- `service_points` keeps branch and ATM records for distance questions; each also has a
  searchable passage (`passage_type = 'service_point'`).
- Revision 0001's check constraints were named twice over by the naming convention
  (`ck_datasets_ck_datasets_status`); they get their intended names. Names here are final
  (`op.f`), so the convention does not prefix them again.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "rag"
TEXT_ARRAY = pg.ARRAY(sa.Text())
EMPTY = sa.text("'{}'")
RENAMED = {
    "datasets": ["ready_is_published", "source", "status"],
}


def upgrade() -> None:
    for table, names in RENAMED.items():
        for name in names:
            op.execute(
                f"ALTER TABLE {SCHEMA}.{table} RENAME CONSTRAINT "
                f"ck_{table}_ck_{table}_{name} TO ck_{table}_{name}"
            )
    op.add_column(
        "datasets",
        sa.Column("embedded_count", sa.Integer(), nullable=False, server_default="0"),
        schema=SCHEMA,
    )

    op.create_table(
        "service_points",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "dataset_id",
            sa.Uuid(),
            sa.ForeignKey(f"{SCHEMA}.datasets.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("point_id", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("language", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("address", sa.Text()),
        sa.Column("latitude", sa.Double()),
        sa.Column("longitude", sa.Double()),
        sa.Column("opening_hours", TEXT_ARRAY, nullable=False, server_default=EMPTY),
        sa.Column("phones", TEXT_ARRAY, nullable=False, server_default=EMPTY),
        sa.Column("emails", TEXT_ARRAY, nullable=False, server_default=EMPTY),
        sa.Column("metro_stations", TEXT_ARRAY, nullable=False, server_default=EMPTY),
        sa.Column("features", TEXT_ARRAY, nullable=False, server_default=EMPTY),
        sa.Column("branch_code", sa.Integer()),
        sa.Column("source_url", sa.Text(), nullable=False),
        sa.UniqueConstraint(
            "dataset_id",
            "point_id",
            "language",
            name=op.f("uq_service_points_dataset_id_point_id_language"),
        ),
        sa.CheckConstraint(
            "kind IN ('branch', 'department', 'atm', 'payment_terminal', 'abroad_office')",
            name=op.f("ck_service_points_kind"),
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_service_points_dataset_id_kind", "service_points", ["dataset_id", "kind"], schema=SCHEMA
    )

    op.add_column(
        "passages",
        sa.Column(
            "service_point_id",
            sa.Uuid(),
            sa.ForeignKey(f"{SCHEMA}.service_points.id", ondelete="CASCADE"),
        ),
        schema=SCHEMA,
    )
    op.add_column(
        "passages",
        sa.Column("embedding_key", sa.Text(), nullable=False, server_default=""),
        schema=SCHEMA,
    )
    op.alter_column("passages", "embedding_key", server_default=None, schema=SCHEMA)
    op.create_index("ix_passages_embedding_key", "passages", ["embedding_key"], schema=SCHEMA)
    op.drop_constraint("ck_passages_ck_passages_passage_type", "passages", schema=SCHEMA)
    op.create_check_constraint(
        op.f("ck_passages_passage_type"),
        "passages",
        "passage_type IN ('prose', 'faq', 'table', 'service_point')",
        schema=SCHEMA,
    )


def downgrade() -> None:
    op.drop_constraint("ck_passages_passage_type", "passages", schema=SCHEMA)
    op.execute(f"DELETE FROM {SCHEMA}.passages WHERE passage_type = 'service_point'")
    op.create_check_constraint(
        op.f("ck_passages_ck_passages_passage_type"),
        "passages",
        "passage_type IN ('prose', 'faq', 'table')",
        schema=SCHEMA,
    )
    op.drop_index("ix_passages_embedding_key", "passages", schema=SCHEMA)
    op.drop_column("passages", "embedding_key", schema=SCHEMA)
    op.drop_column("passages", "service_point_id", schema=SCHEMA)
    op.drop_table("service_points", schema=SCHEMA)
    op.drop_column("datasets", "embedded_count", schema=SCHEMA)
    for table, names in RENAMED.items():
        for name in names:
            op.execute(
                f"ALTER TABLE {SCHEMA}.{table} RENAME CONSTRAINT "
                f"ck_{table}_{name} TO ck_{table}_ck_{table}_{name}"
            )
