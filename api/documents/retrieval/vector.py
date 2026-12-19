import paradedb
from sqlalchemy import Float, select, type_coerce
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


class VectorRetriever:
    name: str = "vector"

    def __init__(self, session: AsyncSession, embedder: QueryEmbedder) -> None:
        self.session = session
        self.embedder = embedder

    async def retrieve(self, request: RetrievalRequest) -> list[RetrievedChunk]:
        query_embedding = list(await self.embedder.embed_query(request.query))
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
                *build_filter_conditions(request.filters),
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
