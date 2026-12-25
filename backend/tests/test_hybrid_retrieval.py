import asyncio

import pytest
import structlog.testing

from rag_core.documents.retrieval.contracts import (
    RetrievalRequest,
    RetrievedChunk,
)
from rag_core.documents.retrieval.hybrid import HybridRetriever
from rag_core.documents.schemas import Citation


class StaticBranchRetriever:
    def __init__(self, name: str, results: list[RetrievedChunk]) -> None:
        self.name = name
        self.results = results
        self.requests: list[RetrievalRequest] = []

    async def retrieve(self, request: RetrievalRequest) -> list[RetrievedChunk]:
        self.requests.append(request)
        return self.results[: request.top_k]


def _make_chunk(chunk_id: int, score: float, provision_id: int) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=chunk_id,
        score=score,
        content=f"content {chunk_id}",
        citation=Citation(
            src_url="https://example.com",
            title=f"Article {provision_id}",
            provision_id=provision_id,
            document_version="original",
            section_type="article",
            article_number=str(provision_id),
        ),
    )


def test_hybrid_retriever_logs_branch_ranks_and_scores() -> None:
    bm25_results = [
        _make_chunk(chunk_id=10, score=12.5, provision_id=1),
        _make_chunk(chunk_id=20, score=8.0, provision_id=2),
    ]
    vector_results = [
        _make_chunk(chunk_id=30, score=0.91, provision_id=3),
        _make_chunk(chunk_id=20, score=0.84, provision_id=2),
    ]
    retriever = HybridRetriever(
        bm25=StaticBranchRetriever("bm25", bm25_results),
        vector=StaticBranchRetriever("vector", vector_results),
        candidate_top_k=10,
        rank_constant=60,
    )

    with structlog.testing.capture_logs() as logs:
        results = asyncio.run(
            retriever.retrieve(RetrievalRequest(query="high risk ai", top_k=3))
        )

    assert [chunk.chunk_id for chunk in results] == [20, 10, 30]
    assert len(logs) == 1
    entry = logs[0]
    assert entry["log_level"] == "debug"
    assert entry["event"] == "Hybrid retrieval completed"
    assert entry["branch_k"] == 10
    assert entry["top_k"] == 3
    assert entry["bm25_count"] == 2
    assert entry["vector_count"] == 2

    candidates = entry["candidates"]
    assert candidates == [
        {
            "rank": 1,
            "chunk_id": 20,
            "provision_id": 2,
            "rrf_score": pytest.approx(2 / 62),
            "bm25_rank": 2,
            "bm25_score": 8.0,
            "vector_rank": 2,
            "vector_score": 0.84,
        },
        {
            "rank": 2,
            "chunk_id": 10,
            "provision_id": 1,
            "rrf_score": pytest.approx(1 / 61),
            "bm25_rank": 1,
            "bm25_score": 12.5,
            "vector_rank": None,
            "vector_score": None,
        },
        {
            "rank": 3,
            "chunk_id": 30,
            "provision_id": 3,
            "rrf_score": pytest.approx(1 / 61),
            "bm25_rank": None,
            "bm25_score": None,
            "vector_rank": 1,
            "vector_score": 0.91,
        },
    ]


@pytest.mark.parametrize("candidate_top_k", [0, -1])
def test_hybrid_retriever_rejects_non_positive_candidate_top_k(
    candidate_top_k: int,
) -> None:
    branch = StaticBranchRetriever("branch", [])
    with pytest.raises(ValueError, match="candidate_top_k must be positive"):
        HybridRetriever(
            bm25=branch,
            vector=branch,
            candidate_top_k=candidate_top_k,
        )


@pytest.mark.parametrize("rank_constant", [0, -5])
def test_hybrid_retriever_rejects_non_positive_rank_constant(
    rank_constant: int,
) -> None:
    branch = StaticBranchRetriever("branch", [])
    with pytest.raises(ValueError, match="rank_constant must be positive"):
        HybridRetriever(
            bm25=branch,
            vector=branch,
            rank_constant=rank_constant,
        )


def test_hybrid_retriever_requires_session_and_embedder_without_branches() -> None:
    with pytest.raises(ValueError, match="session is required"):
        HybridRetriever()


def test_hybrid_retriever_embeds_query_before_touching_db_session() -> None:
    events: list[str] = []

    class _TrackingBranch:
        def __init__(self, name: str) -> None:
            self.name = name

        async def retrieve(self, request: RetrievalRequest) -> list[RetrievedChunk]:
            events.append(self.name)
            return []

    retriever = HybridRetriever(
        bm25=_TrackingBranch("bm25"),
        vector=_TrackingBranch("vector"),
    )
    asyncio.run(retriever.retrieve(RetrievalRequest(query="high risk ai", top_k=5)))
    assert events == ["vector", "bm25"]
