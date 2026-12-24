from abc import abstractmethod
from collections.abc import Sequence
from typing import Annotated, Protocol

from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import ColumnElement, and_, or_

from rag_core.documents.models import Chunk, chunks_table
from rag_core.documents.schemas import Citation, parse_section_type

NonEmptyStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class RetrievalFilters(BaseModel):
    model_config = ConfigDict(frozen=True)

    document_version: NonEmptyStr | None = None
    include_original_recitals: bool = False
    section_type: NonEmptyStr | None = None
    chapter_number: NonEmptyStr | None = None


class RetrievalRequest(BaseModel):
    model_config = ConfigDict(frozen=True)
    query: NonEmptyStr
    top_k: int = Field(default=10, gt=0)
    filters: RetrievalFilters = Field(default_factory=RetrievalFilters)


class RetrievedChunk(BaseModel):
    model_config = ConfigDict(frozen=True)

    chunk_id: int
    score: float
    content: str
    citation: Citation


class Retriever(Protocol):
    name: str

    @abstractmethod
    async def retrieve(
        self,
        request: RetrievalRequest,
    ) -> Sequence[RetrievedChunk]:
        """Return ranked chunks matching the retrieval request."""


class QueryEmbedder(Protocol):
    @abstractmethod
    async def embed_query(self, query: str) -> Sequence[float]:
        """Return an embedding vector for a user query string."""


def chunk_to_retrieved(chunk: Chunk, *, score: float) -> RetrievedChunk:
    if chunk.id is None:
        raise ValueError("Chunk id must not be None")
    citation = Citation(
        src_url=chunk.src_url,
        title=chunk.title,
        provision_id=chunk.provision_id,
        document_version=chunk.document_version,
        section_type=parse_section_type(chunk.section_type),
        article_number=chunk.article_number,
        annex_number=chunk.annex_number,
        recital_number=chunk.recital_number,
        chapter_number=chunk.chapter_number,
    )
    return RetrievedChunk(
        chunk_id=chunk.id,
        score=score,
        content=chunk.content,
        citation=citation,
    )


def build_filter_conditions(filters: RetrievalFilters) -> list[ColumnElement[bool]]:
    conditions: list[ColumnElement[bool]] = []
    if filters.document_version is not None:
        if filters.include_original_recitals and filters.document_version != "original":
            conditions.append(
                or_(
                    chunks_table.c.document_version == filters.document_version,
                    and_(
                        chunks_table.c.document_version == "original",
                        chunks_table.c.section_type == "recital",
                    ),
                )
            )
        else:
            conditions.append(
                chunks_table.c.document_version == filters.document_version
            )
    if filters.section_type is not None:
        conditions.append(chunks_table.c.section_type == filters.section_type)
    if filters.chapter_number is not None:
        conditions.append(chunks_table.c.chapter_number == filters.chapter_number)
    return conditions
