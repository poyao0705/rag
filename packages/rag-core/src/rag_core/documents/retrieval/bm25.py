import paradedb
from sqlalchemy import func, inspect, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from rag_core.documents.models import Chunk, chunks_table
from rag_core.documents.retrieval.contracts import (
    RetrievalRequest,
    RetrievedChunk,
    build_filter_conditions,
    chunk_to_retrieved,
)


class BM25Retriever:
    name: str = "bm25"

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def retrieve(self, request: RetrievalRequest) -> list[RetrievedChunk]:
        score_expr = func.pdb.score(chunks_table.c.id)

        chunk_attrs = inspect(Chunk).column_attrs
        stmt = (
            select(Chunk, score_expr.label("score"))
            .options(
                defer(chunk_attrs["embedding"].class_attribute, raiseload=True),
                defer(chunk_attrs["chunk_index"].class_attribute, raiseload=True),
            )
            .where(
                or_(
                    paradedb.match_any(chunks_table.c.content, request.query),
                    paradedb.match_any(chunks_table.c.title, request.query),
                ),
                *build_filter_conditions(request.filters),
            )
            .order_by(score_expr.desc(), chunks_table.c.id.asc())
            .limit(request.top_k)
        )

        result = await self.session.execute(stmt)
        rows = result.all()

        retrieved: list[RetrievedChunk] = []
        for chunk, score in rows:
            if chunk.id is None:
                continue
            if not isinstance(score, (int, float)):
                raise TypeError(
                    f"Expected numeric BM25 score, got {type(score).__name__}"
                )
            retrieved.append(chunk_to_retrieved(chunk, score=score))
        return retrieved
