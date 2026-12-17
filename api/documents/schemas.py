from paradedb import ParadeDBField, PgVector, tokenizer
from sqlalchemy import Column, Index, Table, UniqueConstraint
from sqlmodel import Field, SQLModel

from core.embeddings import EMBEDDING_DIM


class ActBase(SQLModel):
    version: str = Field(unique=True)
    content_hash: str
    src_url: str
    celex_id: str


class Act(ActBase, table=True):
    __tablename__ = "acts"  # type: ignore[assignment]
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
    __tablename__ = "provisions"  # type: ignore[assignment]
    __table_args__ = (
        UniqueConstraint("act_id", "eli_id", name="uq_provisions_act_eli"),
    )

    id: int | None = Field(default=None, primary_key=True)
    act_id: int = Field(foreign_key="acts.id", index=True, ondelete="CASCADE")


class ChunkBase(SQLModel):
    chunk_index: int
    content: str
    # Denormalized metadata for single-table ParadeDB BM25 + pgvector pre-filtering
    document_version: str = Field(index=True)
    section_type: str = Field(index=True)
    article_number: str | None = Field(default=None, index=True)
    annex_number: str | None = Field(default=None, index=True)
    recital_number: int | None = Field(default=None, index=True)
    chapter_number: str | None = Field(default=None, index=True)
    title: str
    src_url: str


class Chunk(ChunkBase, table=True):
    __tablename__ = "chunks"  # type: ignore[assignment]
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


_chunks_table: Table = Chunk.__table__  # type: ignore[assignment]

Index(
    "ix_chunks_search",
    ParadeDBField(_chunks_table.c.id),
    ParadeDBField(_chunks_table.c.content),
    ParadeDBField(_chunks_table.c.title),
    ParadeDBField(_chunks_table.c.document_version, tokenizer=tokenizer.literal()),
    ParadeDBField(_chunks_table.c.section_type, tokenizer=tokenizer.literal()),
    ParadeDBField(_chunks_table.c.article_number, tokenizer=tokenizer.literal()),
    ParadeDBField(_chunks_table.c.annex_number, tokenizer=tokenizer.literal()),
    ParadeDBField(_chunks_table.c.recital_number),
    ParadeDBField(_chunks_table.c.chapter_number, tokenizer=tokenizer.literal()),
    postgresql_using="paradedb",
)

Index(
    "ix_chunks_embedding_hnsw",
    _chunks_table.c.embedding,
    postgresql_using="hnsw",
    postgresql_ops={"embedding": "vector_cosine_ops"},
)
