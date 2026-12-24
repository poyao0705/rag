import asyncio
from typing import Any, cast

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from rag_core.documents.models import Chunk
from rag_core.documents.retrieval.bm25 import BM25Retriever
from rag_core.documents.retrieval.contracts import (
    RetrievalFilters,
    RetrievalRequest,
    chunk_to_retrieved,
)


class FakeResult:
    def __init__(self, rows: list[tuple[Chunk, float]]) -> None:
        self._rows = rows

    def all(self) -> list[tuple[Chunk, float]]:
        return list(self._rows)


class RecordingSession:
    def __init__(self, rows: list[tuple[Chunk, float]]) -> None:
        self.rows = rows
        self.executed: list[Any] = []

    async def execute(self, statement: Any) -> FakeResult:
        self.executed.append(statement)
        return FakeResult(self.rows)


def _sample_chunk(*, chunk_id: int | None) -> Chunk:
    return Chunk(
        id=chunk_id,
        provision_id=42,
        chunk_index=0,
        content="Article 5 — Prohibited AI practices\nSocial scoring is prohibited.",
        document_version="consolidated",
        section_type="article",
        article_number="5",
        chapter_number="II",
        title="Prohibited AI practices",
        src_url="https://eur-lex.europa.eu/ai-act",
    )


def test_bm25_retriever_builds_match_any_query_with_filters_and_maps_chunks() -> None:
    valid_chunk = _sample_chunk(chunk_id=7)
    missing_id_chunk = _sample_chunk(chunk_id=None)
    session = RecordingSession([(valid_chunk, 4.25), (missing_id_chunk, 1.0)])
    retriever = BM25Retriever(cast(AsyncSession, session))

    request = RetrievalRequest(
        query="social scoring",
        top_k=5,
        filters=RetrievalFilters(
            document_version="consolidated",
            include_original_recitals=True,
            section_type="article",
            chapter_number="II",
        ),
    )

    results = asyncio.run(retriever.retrieve(request))

    assert len(session.executed) == 1
    sql = str(session.executed[0].compile(compile_kwargs={"literal_binds": True}))
    assert "chunks.content ||| 'social scoring'" in sql
    assert "chunks.title ||| 'social scoring'" in sql
    assert "pdb.score(chunks.id)" in sql
    assert "chunks.document_version = 'consolidated'" in sql
    assert "chunks.document_version = 'original'" in sql
    assert "chunks.section_type = 'recital'" in sql
    assert "chunks.section_type = 'article'" in sql
    assert "chunks.chapter_number = 'II'" in sql
    assert "ORDER BY pdb.score(chunks.id) DESC, chunks.id ASC" in sql
    assert "LIMIT 5" in sql

    assert len(results) == 1
    hit = results[0]
    assert hit.chunk_id == 7
    assert hit.score == 4.25
    assert hit.content == valid_chunk.content
    assert hit.citation.provision_id == 42
    assert hit.citation.document_version == "consolidated"
    assert hit.citation.article_number == "5"
    assert hit.citation.chapter_number == "II"
    assert hit.citation.title == "Prohibited AI practices"


def test_retrieval_filters_omits_removed_exact_number_fields() -> None:
    fields = RetrievalFilters.model_fields
    assert "article_number" not in fields
    assert "annex_number" not in fields
    assert "recital_number" not in fields


def test_chunk_to_retrieved_rejects_chunk_without_id() -> None:
    with pytest.raises(ValueError, match="Chunk id must not be None"):
        chunk_to_retrieved(_sample_chunk(chunk_id=None), score=1.0)
