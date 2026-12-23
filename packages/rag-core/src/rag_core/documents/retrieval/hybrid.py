from collections.abc import Sequence

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from rag_core.documents.retrieval.bm25 import BM25Retriever
from rag_core.documents.retrieval.contracts import (
    QueryEmbedder,
    RetrievalRequest,
    RetrievedChunk,
    Retriever,
)
from rag_core.documents.retrieval.vector import VectorRetriever

logger = structlog.get_logger()


def _index_branch_results(
    results: Sequence[RetrievedChunk],
) -> dict[int, tuple[int, float]]:
    indexed: dict[int, tuple[int, float]] = {}
    for rank, chunk in enumerate(results, start=1):
        indexed.setdefault(chunk.chunk_id, (rank, chunk.score))
    return indexed


def _build_candidate_breakdown(
    top_results: Sequence[RetrievedChunk],
    bm25_results: Sequence[RetrievedChunk],
    vector_results: Sequence[RetrievedChunk],
) -> list[dict[str, int | float | None]]:
    bm25_index = _index_branch_results(bm25_results)
    vector_index = _index_branch_results(vector_results)

    breakdown: list[dict[str, int | float | None]] = []
    for rank, chunk in enumerate(top_results, start=1):
        bm25_hit = bm25_index.get(chunk.chunk_id)
        vector_hit = vector_index.get(chunk.chunk_id)
        breakdown.append(
            {
                "rank": rank,
                "chunk_id": chunk.chunk_id,
                "provision_id": chunk.citation.provision_id,
                "rrf_score": chunk.score,
                "bm25_rank": bm25_hit[0] if bm25_hit else None,
                "bm25_score": bm25_hit[1] if bm25_hit else None,
                "vector_rank": vector_hit[0] if vector_hit else None,
                "vector_score": vector_hit[1] if vector_hit else None,
            }
        )
    return breakdown


def reciprocal_rank_fusion(
    candidate_lists: Sequence[Sequence[RetrievedChunk]],
    weights: Sequence[float] | None = None,
    rank_constant: int = 60,
) -> list[RetrievedChunk]:
    if rank_constant <= 0:
        raise ValueError("rank_constant must be positive")

    resolved_weights = (
        [1.0] * len(candidate_lists) if weights is None else list(weights)
    )
    if len(resolved_weights) != len(candidate_lists):
        raise ValueError("weights must have the same length as candidate_lists")

    result_map: dict[int, tuple[RetrievedChunk, float]] = {}

    for candidate_list, weight in zip(candidate_lists, resolved_weights, strict=True):
        seen_ids: set[int] = set()
        for rank, chunk in enumerate(candidate_list, start=1):
            if chunk.chunk_id in seen_ids:
                continue
            seen_ids.add(chunk.chunk_id)

            contribution = weight / (rank + rank_constant)
            if chunk.chunk_id not in result_map:
                result_map[chunk.chunk_id] = (chunk, contribution)
            else:
                existing_chunk, existing_score = result_map[chunk.chunk_id]
                result_map[chunk.chunk_id] = (
                    existing_chunk,
                    existing_score + contribution,
                )

    ranked = sorted(
        result_map.values(),
        key=lambda item: (-item[1], item[0].chunk_id),
    )
    return [chunk.model_copy(update={"score": score}) for chunk, score in ranked]


class HybridRetriever:
    name: str = "hybrid"

    def __init__(
        self,
        session: AsyncSession | None = None,
        embedder: QueryEmbedder | None = None,
        *,
        bm25: Retriever | None = None,
        vector: Retriever | None = None,
        candidate_top_k: int | None = None,
        rank_constant: int = 60,
        bm25_weight: float = 1.0,
        vector_weight: float = 1.0,
    ) -> None:
        if candidate_top_k is not None and candidate_top_k <= 0:
            raise ValueError("candidate_top_k must be positive")
        if rank_constant <= 0:
            raise ValueError("rank_constant must be positive")

        if bm25 is None:
            if session is None:
                raise ValueError(
                    "session is required when bm25 retriever is not provided"
                )
            resolved_bm25: Retriever = BM25Retriever(session)
        else:
            resolved_bm25 = bm25

        if vector is None:
            if session is None:
                raise ValueError(
                    "session is required when vector retriever is not provided"
                )
            if embedder is None:
                raise ValueError(
                    "embedder is required when vector retriever is not provided"
                )
            resolved_vector: Retriever = VectorRetriever(session, embedder)
        else:
            resolved_vector = vector

        self.candidate_top_k = candidate_top_k
        self.rank_constant = rank_constant
        self.bm25_weight = bm25_weight
        self.vector_weight = vector_weight
        self.bm25 = resolved_bm25
        self.vector = resolved_vector

    async def retrieve(self, request: RetrievalRequest) -> list[RetrievedChunk]:
        branch_k = (
            max(self.candidate_top_k, request.top_k)
            if self.candidate_top_k is not None
            else max(request.top_k * 3, 30)
        )
        branch_request = request.model_copy(update={"top_k": branch_k})

        bm25_results = await self.bm25.retrieve(branch_request)
        vector_results = await self.vector.retrieve(branch_request)

        fused = reciprocal_rank_fusion(
            [bm25_results, vector_results],
            weights=[self.bm25_weight, self.vector_weight],
            rank_constant=self.rank_constant,
        )
        top_results = fused[: request.top_k]

        logger.debug(
            "Hybrid retrieval completed",
            branch_k=branch_k,
            top_k=request.top_k,
            bm25_count=len(bm25_results),
            vector_count=len(vector_results),
            candidates=_build_candidate_breakdown(
                top_results, bm25_results, vector_results
            ),
        )
        return top_results
