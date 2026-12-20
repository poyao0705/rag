from collections.abc import Sequence
from typing import Annotated, Protocol

from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import ColumnElement, and_, or_

from documents.models import chunks_table
from documents.schemas import Citation

NonEmptyStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class RetrievalFilters(BaseModel):
    model_config = ConfigDict(frozen=True)

    document_version: NonEmptyStr | None = None
    include_original_recitals: bool = False
    section_type: NonEmptyStr | None = None
    article_number: NonEmptyStr | None = None
    annex_number: NonEmptyStr | None = None
    recital_number: int | None = Field(default=None, gt=0)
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

    async def retrieve(
        self,
        request: RetrievalRequest,
    ) -> Sequence[RetrievedChunk]: ...


class QueryEmbedder(Protocol):
    async def embed_query(self, query: str) -> Sequence[float]: ...


def to_retrieved_chunk(
    *,
    chunk_id: int,
    score: float,
    content: str,
    # citation's fields:
    src_url: str,
    title: str,
    provision_id: int,
    document_version: str,
    section_type: str,
    article_number: str | None = None,
    annex_number: str | None = None,
    recital_number: int | None = None,
    chapter_number: str | None = None,
) -> RetrievedChunk:
    citation = Citation(
        src_url=src_url,
        title=title,
        provision_id=provision_id,
        document_version=document_version,
        section_type=section_type,
        article_number=article_number,
        annex_number=annex_number,
        recital_number=recital_number,
        chapter_number=chapter_number,
    )
    return RetrievedChunk(
        chunk_id=chunk_id,
        score=score,
        content=content,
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
    if filters.article_number is not None:
        conditions.append(chunks_table.c.article_number == filters.article_number)
    if filters.annex_number is not None:
        conditions.append(chunks_table.c.annex_number == filters.annex_number)
    if filters.recital_number is not None:
        conditions.append(chunks_table.c.recital_number == filters.recital_number)
    if filters.chapter_number is not None:
        conditions.append(chunks_table.c.chapter_number == filters.chapter_number)
    return conditions
