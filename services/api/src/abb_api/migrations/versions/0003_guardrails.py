"""Guardrails on messages: what was removed from the question, which guardrail changed the
reply, and the model's original text when it was replaced.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-21
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SCHEMA = "app"


def upgrade() -> None:
    op.add_column(
        "messages",
        sa.Column(
            "redactions",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
        ),
        schema=SCHEMA,
    )
    op.add_column("messages", sa.Column("guardrail", sa.Text()), schema=SCHEMA)
    op.add_column("messages", sa.Column("model_answer", sa.Text()), schema=SCHEMA)


def downgrade() -> None:
    for name in ("model_answer", "guardrail", "redactions"):
        op.drop_column("messages", name, schema=SCHEMA)
