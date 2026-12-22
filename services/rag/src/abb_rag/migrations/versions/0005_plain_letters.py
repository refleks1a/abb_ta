"""Keyword search without Azerbaijani's own letters: "voen" finds "VÖEN".

Many people type Azerbaijani on an English keyboard. Both the index and the question now
compare "ə" as "e", "ş" as "s", and so on. Existing snapshots are rewritten in place; new
ones get the same expression from ingestion (`abb_rag.lexical.lexical_document`).

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-22
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


PLAIN = "translate({}, 'ÇçƏəĞğIıİÖöŞşÜü', 'cceeggiiioossuu')"


def _rewrite(letters: str) -> None:
    """Index every passage again, as revision 0003 does, with `letters` around each text."""
    about = "rag.pages.title || ' ' || array_to_string(rag.passages.heading_path, ' ')"
    labels = r"""CASE rag.passages.passage_type
        WHEN 'table' THEN coalesce((
            SELECT string_agg(label[1], ' ')
            FROM regexp_matches(rag.passages.display_text, '^([^:\n]{1,80}):', 'gn') AS label
        ), '')
        WHEN 'faq' THEN split_part(rag.passages.display_text, E'\n', 1)
        ELSE ''
        END"""
    op.execute(
        f"""
        UPDATE rag.passages
        SET lexical =
            setweight(to_tsvector('simple', {letters.format(about)}), 'A')
            || setweight(to_tsvector('simple', {letters.format(labels)}), 'A')
            || setweight(to_tsvector('simple', {letters.format("rag.passages.display_text")}), 'B')
        FROM rag.pages
        WHERE rag.pages.id = rag.passages.page_id
        """
    )


def upgrade() -> None:
    _rewrite(PLAIN)


def downgrade() -> None:
    _rewrite("{}")
