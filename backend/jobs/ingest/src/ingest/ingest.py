import asyncio
import hashlib

import httpx
import structlog
from langchain_text_splitters import RecursiveCharacterTextSplitter
from openai import APIError, AsyncOpenAI
from sqlalchemy import delete
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlmodel import col, select

from ingest.extraction import (
    CELLAR_CELEX_BASE_URL,
    HEADERS,
    SOURCES,
    ExtractedProvision,
    extract_provisions,
)
from rag_core.config import settings
from rag_core.db import create_db_engine, create_sessionmaker
from rag_core.documents.models import (
    Act,
    ActBase,
    Chunk,
    ChunkBase,
    ChunkDraft,
    Provision,
    ProvisionBase,
)
from rag_core.documents.schemas import build_eli_id
from rag_core.embeddings import create_openai_client, embed_texts
from rag_core.logging import setup_logging

logger = structlog.get_logger()

CHUNK_SIZE = 450
CHUNK_OVERLAP = 50

TEXT_SPLITTER = RecursiveCharacterTextSplitter.from_tiktoken_encoder(
    model_name=settings.embedding_model,
    chunk_size=CHUNK_SIZE,
    chunk_overlap=CHUNK_OVERLAP,
    separators=["\n\n", "\n", ". ", "; ", " ", ""],
    keep_separator="end",
)


def _compute_content_hash(html: str) -> str:
    payload = f"{settings.embedding_model}:{CHUNK_SIZE}:{CHUNK_OVERLAP}\n{html}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _to_provision(raw: ExtractedProvision) -> ProvisionBase:
    section_type = raw["section_type"]
    if section_type == "article":
        article_num = raw.get("article_number")
        if article_num is None:
            raise ValueError("Article provision missing article_number")
        eli_id = build_eli_id("article", article_num)
    elif section_type == "annex":
        annex_num = raw.get("annex_number")
        if annex_num is None:
            raise ValueError("Annex provision missing annex_number")
        eli_id = build_eli_id("annex", annex_num)
    else:
        recital_num = raw.get("recital_number")
        if recital_num is None:
            raise ValueError("Recital provision missing recital_number")
        eli_id = build_eli_id("recital", recital_num)

    return ProvisionBase(
        eli_id=eli_id,
        section_type=section_type,
        article_number=raw.get("article_number"),
        annex_number=raw.get("annex_number"),
        recital_number=raw.get("recital_number"),
        chapter_number=raw.get("chapter_number"),
        chapter_title=raw.get("chapter_title"),
        section_number=raw.get("section_number"),
        section_title=raw.get("section_title"),
        title=raw["title"],
        content=raw["content"],
    )


CHUNK_UPDATE_COLS = (
    *(name for name in ChunkBase.model_fields if name != "chunk_index"),
    "embedding",
)


def _chunk_provision(
    provision: ProvisionBase,
    version: str,
    src_url: str,
) -> list[ChunkDraft]:
    lines = provision.content.splitlines()
    if provision.section_type == "article":
        header = f"Article {provision.article_number} — {provision.title}"
        if lines and lines[0].lower() == f"article {provision.article_number}".lower():
            lines = lines[1:]
        if lines and lines[0].rstrip("`'") == provision.title:
            lines = lines[1:]
    elif provision.section_type == "annex":
        header = f"Annex {provision.annex_number} — {provision.title}"
        if lines and lines[0].lower() == f"annex {provision.annex_number}".lower():
            lines = lines[1:]
        if lines and lines[0] == provision.title:
            lines = lines[1:]
    else:
        header = f"Recital {provision.recital_number}"

    body = "\n".join(lines).strip()
    splits = TEXT_SPLITTER.split_text(body) if body else [""]

    return [
        ChunkDraft(
            chunk_index=idx,
            content=f"{header}\n{text}" if text else header,
            document_version=version,
            section_type=provision.section_type,
            article_number=provision.article_number,
            annex_number=provision.annex_number,
            recital_number=provision.recital_number,
            chapter_number=provision.chapter_number,
            title=provision.title,
            src_url=src_url,
        )
        for idx, text in enumerate(splits)
    ]


async def fetch_source_html(
    http_client: httpx.AsyncClient,
    celex_id: str,
) -> tuple[str, str]:
    url = f"{CELLAR_CELEX_BASE_URL}/{celex_id}"
    response = await http_client.get(url, follow_redirects=True)
    response.raise_for_status()
    return response.text, url


async def ingest_source(
    http_client: httpx.AsyncClient,
    openai_client: AsyncOpenAI,
    sessionmaker: async_sessionmaker[AsyncSession],
    source: dict[str, str],
) -> None:
    html, url = await fetch_source_html(http_client, source["celex_id"])
    act = ActBase(
        version=source["version"],
        celex_id=source["celex_id"],
        src_url=url,
        content_hash=_compute_content_hash(html),
    )

    async with sessionmaker() as session:
        existing_id = await session.scalar(
            select(Act.id)
            .where(Act.version == act.version)
            .where(Act.content_hash == act.content_hash)
        )
    if existing_id is not None:
        logger.info("Document unchanged, skipping", version=act.version)
        return

    raw_provisions = extract_provisions(html, act.version, url)
    if not raw_provisions:
        raise RuntimeError(f"No provisions extracted for {act.version!r} from {url}")
    provisions_with_chunks: list[tuple[ProvisionBase, list[ChunkDraft]]] = []
    for raw in raw_provisions:
        provision = _to_provision(raw)
        chunks = _chunk_provision(provision, act.version, url)
        provisions_with_chunks.append((provision, chunks))

    all_chunks = [chunk for _, chunks in provisions_with_chunks for chunk in chunks]
    all_embeddings = await embed_texts(
        openai_client, [chunk.content for chunk in all_chunks]
    )
    for chunk, embedding in zip(all_chunks, all_embeddings, strict=True):
        chunk.embedding = embedding

    total_chunks = 0
    async with sessionmaker() as session:
        act_id = await session.scalar(
            pg_insert(Act)
            .values(**act.model_dump())
            .on_conflict_do_update(
                index_elements=[col(Act.version)],
                set_=act.model_dump(exclude={"version"}),
            )
            .returning(col(Act.id))
        )
        if act_id is None:
            raise RuntimeError(f"Failed to upsert act {act.version!r}")

        for provision, chunks in provisions_with_chunks:
            prov_data = provision.model_dump()
            provision_id = await session.scalar(
                pg_insert(Provision)
                .values(act_id=act_id, **prov_data)
                .on_conflict_do_update(
                    index_elements=[col(Provision.act_id), col(Provision.eli_id)],
                    set_={k: v for k, v in prov_data.items() if k != "eli_id"},
                )
                .returning(col(Provision.id))
            )
            if provision_id is None:
                raise RuntimeError(f"Failed to upsert provision {provision.eli_id!r}")

            if chunks:
                chunk_stmt = pg_insert(Chunk).values(
                    [{"provision_id": provision_id, **c.model_dump()} for c in chunks]
                )
                await session.execute(
                    chunk_stmt.on_conflict_do_update(
                        index_elements=[
                            col(Chunk.provision_id),
                            col(Chunk.chunk_index),
                        ],
                        set_={
                            name: chunk_stmt.excluded[name]
                            for name in CHUNK_UPDATE_COLS
                        },
                    )
                )

            await session.execute(
                delete(Chunk)
                .where(col(Chunk.provision_id) == provision_id)
                .where(col(Chunk.chunk_index) >= len(chunks))
            )
            total_chunks += len(chunks)

        kept_eli_ids = [provision.eli_id for provision, _ in provisions_with_chunks]
        await session.execute(
            delete(Provision)
            .where(col(Provision.act_id) == act_id)
            .where(col(Provision.eli_id).not_in(kept_eli_ids))
        )

        await session.commit()

    logger.info(
        "Ingested act",
        version=act.version,
        act_id=act_id,
        provisions=len(provisions_with_chunks),
        chunks=total_chunks,
    )


async def main() -> None:
    setup_logging(env_id=settings.env_id, log_level=settings.log_level)
    engine = create_db_engine()
    sessionmaker = create_sessionmaker(engine)

    try:
        async with (
            httpx.AsyncClient(timeout=30.0, headers=HEADERS) as http_client,
            create_openai_client() as openai_client,
        ):
            for version, celex_id in SOURCES.items():
                await ingest_source(
                    http_client,
                    openai_client,
                    sessionmaker,
                    {"version": version, "celex_id": celex_id},
                )

    except httpx.HTTPError as e:
        logger.exception("Failed to fetch document", error=str(e))
        raise SystemExit(1) from e

    except APIError as e:
        logger.exception("Failed to generate embeddings", error=str(e))
        raise SystemExit(1) from e

    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
