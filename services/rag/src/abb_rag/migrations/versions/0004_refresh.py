"""Refresh jobs, and the export file of each snapshot.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-22
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "rag"


def _time(name: str, *, now: bool = False) -> sa.Column[object]:
    default = sa.func.now() if now else None
    return sa.Column(name, sa.DateTime(timezone=True), nullable=not now, server_default=default)


def upgrade() -> None:
    op.create_table(
        "exports",
        sa.Column(
            "dataset_id",
            sa.Uuid(),
            sa.ForeignKey(f"{SCHEMA}.datasets.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("gzip", sa.LargeBinary(), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        schema=SCHEMA,
    )
    op.create_table(
        "refresh_jobs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("stage", sa.Text(), nullable=False),
        sa.Column("step", sa.Text()),
        sa.Column("done", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("total", sa.Integer(), nullable=False, server_default="0"),
        _time("created_at", now=True),
        _time("seen_at"),
        _time("finished_at"),
        sa.Column(
            "dataset_id",
            sa.Uuid(),
            sa.ForeignKey(f"{SCHEMA}.datasets.id", ondelete="SET NULL"),
        ),
        sa.Column("error", sa.Text()),
        sa.CheckConstraint(
            "stage IN ('queued', 'crawling', 'indexing', 'ready', 'failed')",
            name=op.f("ck_refresh_jobs_stage"),
        ),
        schema=SCHEMA,
    )
    # At most one refresh runs, however many people click at once.
    op.execute(
        "CREATE UNIQUE INDEX uq_refresh_jobs_active ON rag.refresh_jobs ((true)) "
        "WHERE stage IN ('queued', 'crawling', 'indexing')"
    )


def downgrade() -> None:
    op.drop_table("refresh_jobs", schema=SCHEMA)
    op.drop_table("exports", schema=SCHEMA)
