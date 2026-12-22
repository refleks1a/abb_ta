"""Reply types: "which product?" questions with their options, and comparison tables.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-22
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "app"


def upgrade() -> None:
    op.add_column("messages", sa.Column("reply_type", sa.Text()), schema=SCHEMA)
    op.add_column(
        "messages",
        sa.Column(
            "options",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
        ),
        schema=SCHEMA,
    )
    op.add_column("messages", sa.Column("comparison", postgresql.JSONB()), schema=SCHEMA)
    op.execute("UPDATE app.messages SET reply_type = 'answer' WHERE status = 'completed'")


def downgrade() -> None:
    for name in ("comparison", "options", "reply_type"):
        op.drop_column("messages", name, schema=SCHEMA)
