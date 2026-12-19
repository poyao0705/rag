import paradedb
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from documents.models import Chunk, chunks_table
from documents.retrieval.contracts import (
    RetrievalRequest,
    RetrievedChunk,
    build_filter_conditions,
    to_retrieved_chunk,
)


class BM25Retriever:
    name: str = "bm25"

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def retrieve(self, request: RetrievalRequest) -> list[RetrievedChunk]:
        score_expr = func.pdb.score(chunks_table.c.id)

        stmt = (
            select(Chunk, score_expr.label("score"))
            .options(
                defer(Chunk.embedding, raiseload=True),  # type: ignore[arg-type]
                defer(Chunk.chunk_index, raiseload=True),  # type: ignore[arg-type]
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
            retrieved.append(
                to_retrieved_chunk(
                    chunk_id=chunk.id,
                    score=float(score),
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
