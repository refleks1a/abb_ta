"""Accounts: who owns a conversation, and guests whose conversations moved to an account.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-22
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "app"


def upgrade() -> None:
    # Conversations from before accounts keep no owner; only the operator's views show them.
    op.add_column("conversations", sa.Column("owner", sa.Text()), schema=SCHEMA)
    op.create_index("ix_conversations_owner", "conversations", ["owner"], schema=SCHEMA)
    op.create_table(
        "claimed_guests",
        sa.Column("owner", sa.Text(), nullable=False),
        sa.Column("claimed_by", sa.Text(), nullable=False),
        sa.Column(
            "claimed_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.PrimaryKeyConstraint("owner", name="pk_claimed_guests"),
        schema=SCHEMA,
    )
    op.execute(
        """
        UPDATE app.conversations AS c SET title = left(first.question, 200)
        FROM (
            SELECT DISTINCT ON (conversation_id) conversation_id, question
            FROM app.messages ORDER BY conversation_id, asked_at, id
        ) AS first
        WHERE first.conversation_id = c.id AND c.title IS NULL
        """
    )


def downgrade() -> None:
    op.drop_table("claimed_guests", schema=SCHEMA)
    op.drop_index("ix_conversations_owner", "conversations", schema=SCHEMA)
    op.drop_column("conversations", "owner", schema=SCHEMA)
