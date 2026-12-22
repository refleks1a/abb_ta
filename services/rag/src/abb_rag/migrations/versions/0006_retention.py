"""Retired snapshots: which passages were cited, and the status itself.

`cited` starts false for every passage: answers given before this revision are not known
here, as conversations belong to the API's schema. Retirement is off by default.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-22
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "rag"


def _allow(*statuses: str) -> None:
    listed = ", ".join(f"'{status}'" for status in statuses)
    op.execute("ALTER TABLE rag.datasets DROP CONSTRAINT ck_datasets_status")
    op.execute(
        f"ALTER TABLE rag.datasets ADD CONSTRAINT ck_datasets_status CHECK (status IN ({listed}))"
    )


def upgrade() -> None:
    op.add_column(
        "passages",
        sa.Column("cited", sa.Boolean(), nullable=False, server_default=sa.false()),
        schema=SCHEMA,
    )
    # Deleting a service point looks for its passages; without this, by reading them all.
    op.create_index(
        "ix_passages_service_point_id",
        "passages",
        ["service_point_id"],
        schema=SCHEMA,
        postgresql_where=sa.text("service_point_id IS NOT NULL"),
    )
    _allow("indexing", "ready", "failed", "retired")


def downgrade() -> None:
    op.execute(
        "UPDATE rag.datasets SET status = 'failed', error = 'Retired.' WHERE status = 'retired'"
    )
    _allow("indexing", "ready", "failed")
    op.drop_index("ix_passages_service_point_id", "passages", schema=SCHEMA)
    op.drop_column("passages", "cited", schema=SCHEMA)
