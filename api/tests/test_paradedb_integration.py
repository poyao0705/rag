import asyncio

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import OperationalError
from sqlmodel import col

from core.db import create_db_engine, create_sessionmaker
from documents.models import Chunk, chunks_table
from documents.retrieval.bm25 import BM25Retriever
from documents.retrieval.contracts import RetrievalFilters, RetrievalRequest
from documents.retrieval.hybrid import HybridRetriever
from documents.retrieval.vector import VectorRetriever
from mcp_server.server import load_corpus_catalog


class _StaticEmbedder:
    def __init__(self, vector: list[float]) -> None:
        self._vector = vector

    async def embed_query(self, query: str) -> list[float]:
        return self._vector


async def _run_paradedb_smoke() -> None:
    engine = create_db_engine()
    try:
        try:
            async with engine.connect() as conn:
                chunk_count = await conn.scalar(text("SELECT count(*) FROM chunks"))
        except (OSError, OperationalError) as exc:
            pytest.skip(f"ParadeDB unavailable: {exc}")

        if not chunk_count:
            pytest.skip("ParadeDB has no ingested chunks")

        sessionmaker = create_sessionmaker(engine)
        async with sessionmaker() as session:
            catalog = await load_corpus_catalog(session)
            assert catalog.versions

            sample_embedding = await session.scalar(
                select(col(Chunk.embedding))
                .where(chunks_table.c.embedding.is_not(None))
                .limit(1)
            )
            if sample_embedding is None:
                pytest.skip("No embedded chunks available")

            request = RetrievalRequest(
                query="prohibited AI practices",
                top_k=5,
                filters=RetrievalFilters(document_version=catalog.default_version),
            )
            bm25_hits = await BM25Retriever(session).retrieve(request)
            assert bm25_hits
            assert all(hit.score > 0 for hit in bm25_hits)

            vector_hits = await VectorRetriever(
                session, _StaticEmbedder(list(sample_embedding))
            ).retrieve(request)
            assert vector_hits
            assert len(vector_hits) <= request.top_k

            hybrid_hits = await HybridRetriever(
                session, _StaticEmbedder(list(sample_embedding))
            ).retrieve(request)
            assert hybrid_hits
    finally:
        await engine.dispose()


def test_paradedb_live_retrieval_and_catalog_smoke() -> None:
    asyncio.run(_run_paradedb_smoke())
