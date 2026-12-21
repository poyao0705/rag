import argparse
import asyncio
import copy
from collections.abc import AsyncGenerator, Callable, Sequence
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field

from fastmcp import Context, FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.tools import Tool
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from core.config import settings
from core.db import create_db_engine, create_sessionmaker
from core.embeddings import OpenAIQueryEmbedder, create_openai_client
from documents.models import Act, Provision
from documents.retrieval.contracts import (
    QueryEmbedder,
    RetrievalFilters,
    RetrievalRequest,
    RetrievedChunk,
)
from documents.retrieval.hybrid import HybridRetriever
from documents.schemas import (
    Citation,
    ProvisionDocument,
    SectionType,
    build_eli_id,
    parse_section_type,
)

DEFAULT_SEARCH_TOP_K = 10
DEFAULT_DOCUMENT_VERSION = "consolidated"
ORIGINAL_DOCUMENT_VERSION = "original"

BASE_SEARCH_DESCRIPTION = (
    "Search the EU AI Act using hybrid BM25 + vector retrieval. "
    "Leave section_type and chapter_number unset for general questions; "
    "only set them when the user explicitly narrows scope. "
    "Note: chapter_number applies to articles only (annexes and recitals have no chapter)."
)

BASE_GET_PROVISION_DESCRIPTION = (
    "Fetch the complete, unchunked text of a specific EU AI Act provision "
    "(article, annex, or recital) by its identifier. Use this when the user "
    "references a specific provision (e.g. Article 50, Annex III, Recital 7) "
    "or to read the full text of a provision found via search_ai_act."
)


@dataclass(frozen=True)
class CorpusCatalog:
    versions: tuple[str, ...]
    chapters: tuple[tuple[str, str | None], ...]

    @property
    def chapter_numbers(self) -> tuple[str, ...]:
        return tuple(number for number, _ in self.chapters)

    @property
    def default_version(self) -> str | None:
        if DEFAULT_DOCUMENT_VERSION in self.versions:
            return DEFAULT_DOCUMENT_VERSION
        return self.versions[0] if self.versions else None


SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]


@dataclass
class ServerState:
    catalog: CorpusCatalog
    sessionmaker: SessionFactory | None = None
    embedder: QueryEmbedder | None = None
    catalog_lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def require_sessionmaker(self) -> SessionFactory:
        if self.sessionmaker is None:
            raise ToolError("Database session factory is not configured.")
        return self.sessionmaker

    def require_embedder(self) -> QueryEmbedder:
        if self.embedder is None:
            raise ToolError("Query embedder is not configured.")
        return self.embedder


def _get_state(ctx: Context) -> ServerState:
    state = ctx.lifespan_context.get("state")
    if not isinstance(state, ServerState):
        raise ToolError("MCP server state is not initialized.")
    return state


async def load_corpus_catalog(session: AsyncSession) -> CorpusCatalog:
    version_rows = (
        (await session.execute(select(col(Act.version)).order_by(col(Act.version))))
        .scalars()
        .all()
    )

    chapter_rows = (
        await session.execute(
            select(
                col(Provision.chapter_number),
                func.min(col(Provision.chapter_title)),
            )
            .where(col(Provision.chapter_number).is_not(None))
            .group_by(col(Provision.chapter_number))
            .order_by(func.min(col(Provision.id)))
        )
    ).all()

    chapters = tuple(
        (chapter_number, chapter_title)
        for chapter_number, chapter_title in chapter_rows
        if chapter_number is not None
    )
    return CorpusCatalog(versions=tuple(version_rows), chapters=chapters)


def _format_version_hint(catalog: CorpusCatalog) -> str | None:
    if not catalog.versions:
        return None
    versions_str = ", ".join(catalog.versions)
    return (
        f"Available document_version values: {versions_str}. "
        "Leave document_version unset (null) for the latest effective text "
        "(consolidated articles & annexes plus original recitals), "
        "or pass a specific version to restrict strictly to that version."
    )


def _format_search_description(catalog: CorpusCatalog) -> str:
    parts = [BASE_SEARCH_DESCRIPTION]
    if version_hint := _format_version_hint(catalog):
        parts.append(version_hint)
    if catalog.chapters:
        chapter_lines = "\n".join(
            f"- {num}: {title}" if title else f"- {num}"
            for num, title in catalog.chapters
        )
        parts.append(f"Available chapters:\n{chapter_lines}")
    return "\n\n".join(parts)


def _format_get_provision_description(catalog: CorpusCatalog) -> str:
    parts = [BASE_GET_PROVISION_DESCRIPTION]
    if version_hint := _format_version_hint(catalog):
        parts.append(version_hint)
    return "\n\n".join(parts)


def _validate_document_version(document_version: str, catalog: CorpusCatalog) -> None:
    if catalog.versions and document_version not in catalog.versions:
        raise ToolError(
            f"Unknown document_version {document_version!r}. "
            f"Valid options: {list(catalog.versions)}"
        )


async def _ensure_catalog(ctx: Context) -> tuple[ServerState, CorpusCatalog]:
    state = _get_state(ctx)
    if state.catalog.versions:
        return state, state.catalog

    async with state.catalog_lock:
        if state.catalog.versions:
            return state, state.catalog

        if state.sessionmaker is None:
            return state, state.catalog

        async with state.sessionmaker() as session:
            reloaded = await load_corpus_catalog(session)

        if reloaded.versions:
            state.catalog = reloaded
            ctx.fastmcp.add_tool(build_search_tool(reloaded))
            ctx.fastmcp.add_tool(build_get_provision_tool(reloaded))

        return state, reloaded


async def search_ai_act(
    ctx: Context,
    query: str,
    document_version: str | None = None,
    section_type: SectionType | None = None,
    chapter_number: str | None = None,
) -> list[RetrievedChunk]:
    """Search the EU AI Act."""
    state, catalog = await _ensure_catalog(ctx)
    if document_version is not None:
        _validate_document_version(document_version, catalog)
        target_version: str | None = document_version
        include_original_recitals = False
    else:
        target_version = catalog.default_version
        include_original_recitals = (
            target_version is not None
            and target_version != ORIGINAL_DOCUMENT_VERSION
            and ORIGINAL_DOCUMENT_VERSION in catalog.versions
        )

    if (
        chapter_number is not None
        and catalog.chapter_numbers
        and chapter_number not in catalog.chapter_numbers
    ):
        raise ToolError(
            f"Unknown chapter_number {chapter_number!r}. "
            f"Valid options: {list(catalog.chapter_numbers)}"
        )

    sessionmaker = state.require_sessionmaker()
    embedder = state.require_embedder()

    request = RetrievalRequest(
        query=query,
        top_k=DEFAULT_SEARCH_TOP_K,
        filters=RetrievalFilters(
            document_version=target_version,
            include_original_recitals=include_original_recitals,
            section_type=section_type,
            chapter_number=chapter_number,
        ),
    )

    async with sessionmaker() as session:
        retriever = HybridRetriever(session, embedder)
        return await retriever.retrieve(request)


async def get_provision(
    ctx: Context,
    section_type: SectionType,
    number: str,
    document_version: str | None = None,
) -> ProvisionDocument:
    """Fetch a single EU AI Act provision by type and number."""
    state, catalog = await _ensure_catalog(ctx)
    if document_version is not None:
        _validate_document_version(document_version, catalog)
        target_version = document_version
    elif section_type == "recital" and ORIGINAL_DOCUMENT_VERSION in catalog.versions:
        target_version = ORIGINAL_DOCUMENT_VERSION
    else:
        target_version = catalog.default_version or DEFAULT_DOCUMENT_VERSION

    try:
        eli_id = build_eli_id(section_type, number)
    except ValueError as exc:
        raise ToolError(str(exc)) from exc

    sessionmaker = state.require_sessionmaker()
    async with sessionmaker() as session:
        row = (
            await session.execute(
                select(Provision, Act)
                .join(Act, col(Provision.act_id) == col(Act.id))
                .where(
                    col(Act.version) == target_version,
                    col(Provision.eli_id) == eli_id,
                )
            )
        ).first()

        if row is None:
            other_versions = (
                (
                    await session.execute(
                        select(col(Act.version))
                        .join(Provision, col(Provision.act_id) == col(Act.id))
                        .where(col(Provision.eli_id) == eli_id)
                        .order_by(col(Act.version))
                    )
                )
                .scalars()
                .all()
            )
            if other_versions:
                raise ToolError(
                    f"Provision {eli_id!r} was not found in document_version "
                    f"{target_version!r}, but exists in: {list(other_versions)}."
                )
            raise ToolError(
                f"Provision {eli_id!r} not found in document_version {target_version!r}."
            )

        provision, act = row
        if provision.id is None:
            raise ToolError(f"Provision {eli_id!r} is missing a database id.")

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


def _apply_nullable_string_enum(
    schema: dict[str, object],
    prop_name: str,
    values: tuple[str, ...],
) -> None:
    if not values:
        return
    properties = schema.get("properties")
    if not isinstance(properties, dict):
        return
    prop_schema = properties.get(prop_name)
    if not isinstance(prop_schema, dict):
        return
    any_of = prop_schema.get("anyOf")
    if not isinstance(any_of, list):
        return
    for option in any_of:
        if isinstance(option, dict) and option.get("type") == "string":
            option["enum"] = list(values)
            break


def build_search_tool(catalog: CorpusCatalog) -> Tool:
    tool = Tool.from_function(search_ai_act)
    schema = copy.deepcopy(tool.parameters)
    _apply_nullable_string_enum(schema, "document_version", catalog.versions)
    _apply_nullable_string_enum(schema, "chapter_number", catalog.chapter_numbers)

    return tool.model_copy(
        update={
            "parameters": schema,
            "description": _format_search_description(catalog),
        }
    )


def build_get_provision_tool(catalog: CorpusCatalog) -> Tool:
    tool = Tool.from_function(get_provision)
    schema = copy.deepcopy(tool.parameters)
    _apply_nullable_string_enum(schema, "document_version", catalog.versions)

    return tool.model_copy(
        update={
            "parameters": schema,
            "description": _format_get_provision_description(catalog),
        }
    )


@asynccontextmanager
async def server_lifespan(server: FastMCP) -> AsyncGenerator[dict[str, ServerState]]:
    async with AsyncExitStack() as stack:
        engine = create_db_engine()
        stack.push_async_callback(engine.dispose)
        openai_client = await stack.enter_async_context(create_openai_client())
        sessionmaker = create_sessionmaker(engine)

        async with sessionmaker() as session:
            catalog = await load_corpus_catalog(session)

        server.add_tool(build_search_tool(catalog))
        server.add_tool(build_get_provision_tool(catalog))

        yield {
            "state": ServerState(
                catalog=catalog,
                sessionmaker=sessionmaker,
                embedder=OpenAIQueryEmbedder(openai_client),
            )
        }


mcp = FastMCP(
    "eu-ai-act",
    lifespan=server_lifespan,
    on_duplicate="replace",
)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run the EU AI Act FastMCP server over Streamable HTTP."
    )
    parser.add_argument("--host", default=settings.mcp_host)
    parser.add_argument("--port", type=int, default=settings.mcp_port)
    parser.add_argument("--path", default=settings.mcp_path)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> None:
    args = parse_args(argv)
    mcp.run(
        transport="http",
        host=args.host,
        port=args.port,
        path=args.path,
        show_banner=False,
    )


if __name__ == "__main__":
    main()
