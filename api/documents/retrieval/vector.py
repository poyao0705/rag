import paradedb
from sqlalchemy import Float, select, text, type_coerce
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from documents.models import Chunk, chunks_table
from documents.retrieval.contracts import (
    QueryEmbedder,
    RetrievalRequest,
    RetrievedChunk,
    build_filter_conditions,
    to_retrieved_chunk,
)

DEFAULT_HNSW_EF_SEARCH = 40
MAX_HNSW_EF_SEARCH = 1000


class VectorRetriever:
    name: str = "vector"

    def __init__(
        self,
        session: AsyncSession,
        embedder: QueryEmbedder,
        *,
        ef_search: int = DEFAULT_HNSW_EF_SEARCH,
    ) -> None:
        if not 1 <= ef_search <= MAX_HNSW_EF_SEARCH:
            raise ValueError(f"ef_search must be between 1 and {MAX_HNSW_EF_SEARCH}")
        self.session = session
        self.embedder = embedder
        self.ef_search = ef_search

    async def retrieve(self, request: RetrievalRequest) -> list[RetrievedChunk]:
        query_embedding = list(await self.embedder.embed_query(request.query))
        filter_conditions = build_filter_conditions(request.filters)

        # Setting expansion factor so that the retrieved docs are not capped at default number: 40
        ef_search = min(max(self.ef_search, request.top_k), MAX_HNSW_EF_SEARCH)
        # Setting iterative scan to strict_order so that it scans deeper and retrieves more docs when retrieved docs don't meet the request top_k
        iterative_scan = (
            "strict_order" if filter_conditions or request.top_k > ef_search else "off"
        )
        await self.session.execute(
            text(
                "SELECT set_config('hnsw.ef_search', :ef_search, true), "
                "set_config('hnsw.iterative_scan', :iterative_scan, true)"
            ),
            {"ef_search": str(ef_search), "iterative_scan": iterative_scan},
        )

        distance_expr = paradedb.cosine_distance(
            chunks_table.c.embedding, query_embedding
        )

        stmt = (
            select(Chunk, type_coerce(distance_expr, Float).label("distance"))
            .options(
                defer(Chunk.embedding, raiseload=True),  # type: ignore[arg-type]
                defer(Chunk.chunk_index, raiseload=True),  # type: ignore[arg-type]
            )
            .where(
                chunks_table.c.embedding.is_not(None),
                *filter_conditions,
            )
            .order_by(distance_expr.asc(), chunks_table.c.id.asc())
            .limit(request.top_k)
        )

        result = await self.session.execute(stmt)
        rows = result.all()

        retrieved: list[RetrievedChunk] = []
        for chunk, distance in rows:
            if chunk.id is None:
                continue
            retrieved.append(
                to_retrieved_chunk(
                    chunk_id=chunk.id,
                    score=1.0 - float(distance),
                    content=chunk.content,
                    src_url=chunk.src_url,
                    title=chunk.title,
                    provision_id=chunk.provision_id,
                    document_version=chunk.document_version,
                    section_type=chunk.section_type,
                    article_number=chunk.article_number,
                    annex_number=chunk.annex_number,
                    recital_number=chunk.recital_number,
                    chapter_number=chunk.chapter_number,
                )
            )
        return retrieved
