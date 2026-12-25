"""drop unused chunk exact-number indexes

Revision ID: 9a4e7c21b80f
Revises: 2ce26bc4d651
Create Date: 2026-12-25 13:00:00.000000

"""

from collections.abc import Sequence

import paradedb.sqlalchemy.alembic  # noqa: F401
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "9a4e7c21b80f"
down_revision: str | Sequence[str] | None = "2ce26bc4d651"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Drop unused exact-number indexes from chunks."""
    op.drop_paradedb_index("ix_chunks_search", if_exists=True, schema="public")  # type: ignore[attr-defined]
    op.drop_index(op.f("ix_chunks_recital_number"), table_name="chunks")
    op.drop_index(op.f("ix_chunks_article_number"), table_name="chunks")
    op.drop_index(op.f("ix_chunks_annex_number"), table_name="chunks")
    op.create_paradedb_index(  # type: ignore[attr-defined]
        "ix_chunks_search",
        "chunks",
        [
            "id",
            "content",
            "title",
            "((document_version)::pdb.literal)",
            "((section_type)::pdb.literal)",
            "((chapter_number)::pdb.literal)",
        ],
        table_schema="public",
    )


def downgrade() -> None:
    """Restore exact-number indexes on chunks."""
    op.drop_paradedb_index("ix_chunks_search", if_exists=True, schema="public")  # type: ignore[attr-defined]
    op.create_index(
        op.f("ix_chunks_annex_number"), "chunks", ["annex_number"], unique=False
    )
    op.create_index(
        op.f("ix_chunks_article_number"), "chunks", ["article_number"], unique=False
    )
    op.create_index(
        op.f("ix_chunks_recital_number"), "chunks", ["recital_number"], unique=False
    )
    op.create_paradedb_index(  # type: ignore[attr-defined]
        "ix_chunks_search",
        "chunks",
        [
            "id",
            "content",
            "title",
            "((document_version)::pdb.literal)",
            "((section_type)::pdb.literal)",
            "((article_number)::pdb.literal)",
            "((annex_number)::pdb.literal)",
            "recital_number",
            "((chapter_number)::pdb.literal)",
        ],
        table_schema="public",
    )
