from typing import TYPE_CHECKING

from paradedb import ParadeDBField, PgVector, tokenizer
from sqlalchemy import Column, Index, Table, UniqueConstraint
from sqlmodel import Field, SQLModel

from rag_core.documents.schemas import Citation, ProvisionDocument, parse_section_type
from rag_core.embeddings import EMBEDDING_DIM


class ActBase(SQLModel):
    version: str = Field(unique=True)
    content_hash: str
    src_url: str
    celex_id: str


class Act(ActBase, table=True):
    if not TYPE_CHECKING:
        __tablename__ = "acts"
    id: int | None = Field(default=None, primary_key=True)


class ProvisionBase(SQLModel):
    eli_id: str
    section_type: str
    article_number: str | None = None
    annex_number: str | None = None
    recital_number: int | None = None
    chapter_number: str | None = None
    chapter_title: str | None = None
    section_number: str | None = None
    section_title: str | None = None
    title: str
    content: str


class Provision(ProvisionBase, table=True):
    if not TYPE_CHECKING:
        __tablename__ = "provisions"
    __table_args__ = (
        UniqueConstraint("act_id", "eli_id", name="uq_provisions_act_eli"),
    )

    id: int | None = Field(default=None, primary_key=True)
    act_id: int = Field(foreign_key="acts.id", index=True, ondelete="CASCADE")


def to_provision_document(provision: Provision, act: Act) -> ProvisionDocument:
    if provision.id is None:
        raise ValueError(f"Provision {provision.eli_id!r} is missing a database id.")
    return ProvisionDocument(
        eli_id=provision.eli_id,
        content=provision.content,
        chapter_title=provision.chapter_title,
        section_number=provision.section_number,
        section_title=provision.section_title,
        citation=Citation(
            provision_id=provision.id,
            document_version=act.version,
            section_type=parse_section_type(provision.section_type),
            article_number=provision.article_number,
            annex_number=provision.annex_number,
            recital_number=provision.recital_number,
            chapter_number=provision.chapter_number,
            title=provision.title,
            src_url=act.src_url,
        ),
    )


class ChunkBase(SQLModel):
    chunk_index: int
    content: str
    document_version: str = Field(index=True)
    section_type: str = Field(index=True)
    article_number: str | None = Field(default=None, index=True)
    annex_number: str | None = Field(default=None, index=True)
    recital_number: int | None = Field(default=None, index=True)
    chapter_number: str | None = Field(default=None, index=True)
    title: str
    src_url: str


class Chunk(ChunkBase, table=True):
    if not TYPE_CHECKING:
        __tablename__ = "chunks"
    __table_args__ = (
        UniqueConstraint("provision_id", "chunk_index", name="uq_chunks_provision_idx"),
    )

    id: int | None = Field(default=None, primary_key=True)
    provision_id: int = Field(
        foreign_key="provisions.id", index=True, ondelete="CASCADE"
    )
    embedding: list[float] | None = Field(
        default=None,
        sa_column=Column(PgVector(EMBEDDING_DIM), nullable=True),
    )


class ChunkDraft(ChunkBase):
    embedding: list[float] | None = None


chunks_table: Table = SQLModel.metadata.tables["chunks"]

Index(
    "ix_chunks_search",
    ParadeDBField(chunks_table.c.id),
    ParadeDBField(chunks_table.c.content),
    ParadeDBField(chunks_table.c.title),
    ParadeDBField(chunks_table.c.document_version, tokenizer=tokenizer.literal()),
    ParadeDBField(chunks_table.c.section_type, tokenizer=tokenizer.literal()),
    ParadeDBField(chunks_table.c.article_number, tokenizer=tokenizer.literal()),
    ParadeDBField(chunks_table.c.annex_number, tokenizer=tokenizer.literal()),
    ParadeDBField(chunks_table.c.recital_number),
    ParadeDBField(chunks_table.c.chapter_number, tokenizer=tokenizer.literal()),
    postgresql_using="paradedb",
)

Index(
    "ix_chunks_embedding_hnsw",
    chunks_table.c.embedding,
    postgresql_using="hnsw",
    postgresql_ops={"embedding": "vector_cosine_ops"},
)
