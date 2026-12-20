"""Conversations pinned to snapshots, and messages with timings and completion status.

Revision ID: 0001
Revises:
Create Date: 2026-12-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "app"
TIMESTAMP = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "conversations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("dataset_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.Text()),
        sa.Column("created_at", TIMESTAMP, nullable=False, server_default=sa.func.now()),
        schema=SCHEMA,
    )

    op.create_table(
        "messages",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "conversation_id",
            sa.Uuid(),
            sa.ForeignKey(f"{SCHEMA}.conversations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("interaction_type", sa.Text(), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("resolved_query", sa.Text()),
        sa.Column("answer", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "cited_passage_ids",
            pg.ARRAY(sa.Uuid()),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("answer_found", sa.Boolean()),
        sa.Column("asked_at", TIMESTAMP, nullable=False, server_default=sa.func.now()),
        sa.Column("first_event_at", TIMESTAMP),
        sa.Column("first_token_at", TIMESTAMP),
        sa.Column("completed_at", TIMESTAMP),
        sa.Column("timings", pg.JSONB(), nullable=False, server_default=sa.text("'{}'")),
        sa.CheckConstraint(
            "interaction_type IN ('question', 'comparison', 'clarification')",
            name="ck_messages_interaction_type",
        ),
        sa.CheckConstraint(
            "status IN ('streaming', 'completed', 'interrupted', 'failed')",
            name="ck_messages_status",
        ),
        schema=SCHEMA,
    )
    op.create_index(
        "ix_messages_conversation_id_asked_at",
        "messages",
        ["conversation_id", "asked_at"],
        schema=SCHEMA,
    )
    op.create_index("ix_messages_asked_at", "messages", ["asked_at"], schema=SCHEMA)


def downgrade() -> None:
    op.drop_table("messages", schema=SCHEMA)
    op.drop_table("conversations", schema=SCHEMA)
