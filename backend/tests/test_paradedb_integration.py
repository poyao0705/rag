import os
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from sqlalchemy import delete, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlmodel import col

from mcp_server.catalog import load_corpus_catalog
from rag_core.db import create_db_engine, create_sessionmaker
from rag_core.documents.models import Act, Chunk, Provision
from rag_core.documents.retrieval.bm25 import BM25Retriever
from rag_core.documents.retrieval.contracts import RetrievalFilters, RetrievalRequest
from rag_core.documents.retrieval.hybrid import HybridRetriever
from rag_core.documents.retrieval.vector import VectorRetriever
from rag_core.embeddings import EMBEDDING_DIM

pytestmark = pytest.mark.asyncio(loop_scope="module")

SMOKE_VERSION = "__smoke_paradedb__"
SMOKE_EMBEDDING = [0.1] * EMBEDDING_DIM


class _StaticEmbedder:
    def __init__(self, vector: list[float]) -> None:
        self._vector = vector

    async def embed_query(self, query: str) -> list[float]:
        return self._vector


def _require_paradedb() -> bool:
    return bool(os.getenv("CI") or os.getenv("REQUIRE_PARADEDB"))


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def paradedb_sessionmaker() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_db_engine()
    try:
        try:
            async with engine.connect() as conn:
                await conn.scalar(text("SELECT 1"))
        except (OSError, OperationalError) as exc:
            if _require_paradedb():
                pytest.fail(f"ParadeDB required in CI but unavailable: {exc}")
            pytest.skip(f"ParadeDB unavailable: {exc}")

        yield create_sessionmaker(engine)
    finally:
        await engine.dispose()


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def seeded_smoke_chunk_id(
    paradedb_sessionmaker: async_sessionmaker[AsyncSession],
) -> AsyncIterator[int]:
    async with paradedb_sessionmaker() as session:
        await session.execute(delete(Act).where(col(Act.version) == SMOKE_VERSION))
        await session.commit()

        act = Act(
            version=SMOKE_VERSION,
            content_hash="smoke-paradedb-hash",
            src_url="https://example.invalid/eu-ai-act-smoke",
            celex_id="SMOKE_PARADEDB",
        )
        session.add(act)
        await session.flush()
        assert act.id is not None

        provision = Provision(
            act_id=act.id,
            eli_id="art_999",
            section_type="article",
            article_number="999",
            chapter_number="II",
            chapter_title="Prohibited AI Practices",
            title="Smoke Test Prohibited AI Practices",
            content="Prohibited AI practices include untargeted social scoring.",
        )
        session.add(provision)
        await session.flush()
        assert provision.id is not None

        chunk = Chunk(
            provision_id=provision.id,
            chunk_index=0,
            content="Article 999 — Prohibited AI practices include untargeted social scoring.",
            document_version=SMOKE_VERSION,
            section_type="article",
            article_number="999",
            chapter_number="II",
            title="Smoke Test Prohibited AI Practices",
            src_url="https://example.invalid/eu-ai-act-smoke",
            embedding=SMOKE_EMBEDDING,
        )
        session.add(chunk)
        await session.commit()
        assert chunk.id is not None
        seeded_chunk_id = chunk.id

    try:
        yield seeded_chunk_id
    finally:
        async with paradedb_sessionmaker() as cleanup_session:
            await cleanup_session.execute(
                delete(Act).where(col(Act.version) == SMOKE_VERSION)
            )
            await cleanup_session.commit()


def _smoke_request() -> RetrievalRequest:
    return RetrievalRequest(
        query="prohibited AI practices social scoring",
        top_k=5,
        filters=RetrievalFilters(document_version=SMOKE_VERSION),
    )


async def test_paradedb_live_catalog_smoke(
    paradedb_sessionmaker: async_sessionmaker[AsyncSession],
    seeded_smoke_chunk_id: int,
) -> None:
    async with paradedb_sessionmaker() as session:
        catalog = await load_corpus_catalog(session)
    assert SMOKE_VERSION in catalog.versions


async def test_paradedb_live_bm25_retrieval_smoke(
    paradedb_sessionmaker: async_sessionmaker[AsyncSession],
    seeded_smoke_chunk_id: int,
) -> None:
    async with paradedb_sessionmaker() as session:
        bm25_hits = await BM25Retriever(session).retrieve(_smoke_request())
    assert any(hit.chunk_id == seeded_smoke_chunk_id for hit in bm25_hits)
    assert all(hit.score > 0 for hit in bm25_hits)


async def test_paradedb_live_vector_retrieval_smoke(
    paradedb_sessionmaker: async_sessionmaker[AsyncSession],
    seeded_smoke_chunk_id: int,
) -> None:
    request = _smoke_request()
    async with paradedb_sessionmaker() as session:
        vector_hits = await VectorRetriever(
            session, _StaticEmbedder(SMOKE_EMBEDDING)
        ).retrieve(request)
    assert any(hit.chunk_id == seeded_smoke_chunk_id for hit in vector_hits)
    assert len(vector_hits) <= request.top_k


async def test_paradedb_live_hybrid_retrieval_smoke(
    paradedb_sessionmaker: async_sessionmaker[AsyncSession],
    seeded_smoke_chunk_id: int,
) -> None:
    async with paradedb_sessionmaker() as session:
        hybrid_hits = await HybridRetriever(
            session, _StaticEmbedder(SMOKE_EMBEDDING)
        ).retrieve(_smoke_request())
    assert any(hit.chunk_id == seeded_smoke_chunk_id for hit in hybrid_hits)
    assert all(hit.score > 0 for hit in hybrid_hits)
