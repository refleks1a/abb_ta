"""Keyword search: index what each passage is about at weight A (its page title and
headings, a table's row labels, an FAQ entry's question) and its text at weight B, so
"VÖEN" as the label of the bank's details row ranks above "VÖEN" in passing.

Before this, `passages.lexical` held the embedding input at a single weight. Existing
snapshots are rewritten in place; new snapshots get the same expression from ingestion
(`abb_rag.lexical.lexical_document`).

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-22
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        r"""
        UPDATE rag.passages
        SET lexical =
            setweight(to_tsvector('simple', rag.pages.title || ' '
                || array_to_string(rag.passages.heading_path, ' ')), 'A')
            || setweight(to_tsvector('simple', CASE rag.passages.passage_type
                WHEN 'table' THEN coalesce((
                    SELECT string_agg(label[1], ' ')
                    FROM regexp_matches(rag.passages.display_text, '^([^:\n]{1,80}):', 'gn')
                        AS label
                ), '')
                WHEN 'faq' THEN split_part(rag.passages.display_text, E'\n', 1)
                ELSE ''
                END), 'A')
            || setweight(to_tsvector('simple', rag.passages.display_text), 'B')
        FROM rag.pages
        WHERE rag.pages.id = rag.passages.page_id
        """
    )


def downgrade() -> None:
    op.execute("UPDATE rag.passages SET lexical = to_tsvector('simple', embedding_input)")
