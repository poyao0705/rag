import argparse
import asyncio
from collections.abc import AsyncGenerator, Callable, Sequence
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field
from typing import Annotated, Self

from fastmcp import Context, FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.tools import Tool
from mcp import types as mcp_types
from openai import AsyncOpenAI
from pydantic import Field
from pydantic_ai.exceptions import (
    ContentFilterError,
    ModelAPIError,
    ModelHTTPError,
    UnexpectedModelBehavior,
    UserError,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from mcp_server.catalog import (
    CorpusCatalog,
    apply_tool_metadata,
    load_corpus_catalog,
)
from mcp_server.risk import (
    DecisionClient,
    RiskClassification,
    RiskReferenceStore,
    classify_use_case,
    create_decision_model,
    load_risk_reference_store,
)
from rag_core.config import settings
from rag_core.db import create_db_engine, create_sessionmaker
from rag_core.documents.models import Act, Provision
from rag_core.documents.retrieval.contracts import (
    QueryEmbedder,
    RetrievalRequest,
    RetrievedChunk,
)
from rag_core.documents.retrieval.hybrid import HybridRetriever
from rag_core.documents.schemas import (
    Citation,
    ProvisionDocument,
    SectionType,
    build_eli_id,
    parse_section_type,
)
from rag_core.embeddings import OpenAIQueryEmbedder, create_openai_client

DEFAULT_SEARCH_TOP_K = 10

CLASSIFY_AI_RISK_DESCRIPTION = (
    "Assess an AI use case description against the EU AI Act risk tiers "
    "(prohibited, high_risk, limited_risk, minimal_risk), returning the "
    "category, calibrated confidence score, tier probabilities, and supporting "
    "legislative citations."
)

SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]


@dataclass
class ServerState:
    catalog: CorpusCatalog
    sessionmaker: SessionFactory
    embedder: QueryEmbedder
    decision_model: DecisionClient
    risk_store: RiskReferenceStore = field(default_factory=RiskReferenceStore.empty)
    catalog_lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def ensure_risk_store(self) -> RiskReferenceStore:
        if self.risk_store.is_ready:
            return self.risk_store
        async with self.catalog_lock:
            if self.risk_store.is_ready:
                return self.risk_store
            if self.catalog.default_version is None:
                return self.risk_store
            async with self.sessionmaker() as session:
                self.risk_store = await load_risk_reference_store(
                    session, self.catalog.default_version
                )
            return self.risk_store

    @classmethod
    async def from_context(cls, ctx: Context) -> Self:
        state = ctx.lifespan_context.get("state")
        if not isinstance(state, cls):
            raise ToolError("MCP server state is not initialized.")
        if state.catalog.versions:
            return state

        reloaded_catalog = False
        async with state.catalog_lock:
            if state.catalog.versions:
                return state
            async with state.sessionmaker() as session:
                reloaded = await load_corpus_catalog(session)
            if reloaded.versions:
                state.catalog = reloaded
                register_tools(ctx.fastmcp, reloaded)
                reloaded_catalog = True
        if reloaded_catalog:
            await ctx.send_notification(mcp_types.ToolListChangedNotification())
        return state


async def search_ai_act(
    ctx: Context,
    query: str,
    document_version: str | None = None,
    section_type: SectionType | None = None,
    chapter_number: str | None = None,
) -> list[RetrievedChunk]:
    """Search the EU AI Act."""
    state = await ServerState.from_context(ctx)
    filters = state.catalog.resolve_search_filters(
        document_version=document_version,
        section_type=section_type,
        chapter_number=chapter_number,
    )
    request = RetrievalRequest(
        query=query,
        top_k=DEFAULT_SEARCH_TOP_K,
        filters=filters,
    )

    async with state.sessionmaker() as session:
        return await HybridRetriever(session, state.embedder).retrieve(request)


async def get_provision(
    ctx: Context,
    section_type: SectionType,
    number: Annotated[
        str,
        Field(
            description=(
                "Provision identifier: article number (e.g. '50', '75a'), "
                "annex Roman numeral (e.g. 'III'), or recital number (e.g. '7')."
            )
        ),
    ],
    document_version: str | None = None,
) -> ProvisionDocument:
    """Fetch a single EU AI Act provision by type and number."""
    state = await ServerState.from_context(ctx)
    target_version = state.catalog.resolve_provision_version(
        section_type=section_type,
        document_version=document_version,
    )

    try:
        eli_id = build_eli_id(section_type, number)
    except ValueError as exc:
        raise ToolError(str(exc)) from exc

    async with state.sessionmaker() as session:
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


def _format_decision_error(exc: Exception) -> str:
    if isinstance(exc, ModelHTTPError):
        details = [f"status_code={exc.status_code}", f"model={exc.model_name}"]
        if exc.provider_error_type:
            details.append(f"type={exc.provider_error_type}")
        if exc.provider_error_code:
            details.append(f"code={exc.provider_error_code}")
        return f"Decision model request failed ({', '.join(details)})."
    if isinstance(exc, UnexpectedModelBehavior):
        return exc.message
    return str(exc)


async def classify_ai_risk(
    ctx: Context,
    use_case: Annotated[
        str,
        Field(
            min_length=1,
            description=(
                "Concrete description of the AI system, its intended purpose, "
                "and deployment context to assess under the EU AI Act."
            ),
        ),
    ],
) -> RiskClassification:
    """Classify an AI use case into its EU AI Act risk tier."""
    if not use_case.strip():
        raise ToolError("use_case must be a non-empty description.")
    state = await ServerState.from_context(ctx)
    risk_store = await state.ensure_risk_store()
    try:
        return await classify_use_case(use_case, risk_store, state.decision_model)
    except (
        ValueError,
        RuntimeError,
        ModelAPIError,
        ModelHTTPError,
        UnexpectedModelBehavior,
        ContentFilterError,
        UserError,
    ) as exc:
        raise ToolError(_format_decision_error(exc)) from exc


def build_search_tool(catalog: CorpusCatalog) -> Tool:
    return apply_tool_metadata(
        Tool.from_function(search_ai_act),
        description=catalog.search_description(),
        enum_fields={
            "document_version": catalog.versions,
            "chapter_number": catalog.chapter_numbers,
        },
    )


def build_get_provision_tool(catalog: CorpusCatalog) -> Tool:
    return apply_tool_metadata(
        Tool.from_function(get_provision),
        description=catalog.get_provision_description(),
        enum_fields={"document_version": catalog.versions},
    )


def build_classify_ai_risk_tool() -> Tool:
    return Tool.from_function(
        classify_ai_risk,
        description=CLASSIFY_AI_RISK_DESCRIPTION,
    )


def register_tools(server: FastMCP, catalog: CorpusCatalog) -> None:
    server.add_tool(build_search_tool(catalog))
    server.add_tool(build_get_provision_tool(catalog))
    server.add_tool(build_classify_ai_risk_tool())


@asynccontextmanager
async def server_lifespan(server: FastMCP) -> AsyncGenerator[dict[str, ServerState]]:
    async with AsyncExitStack() as stack:
        engine = create_db_engine()
        stack.push_async_callback(engine.dispose)
        openai_client = await stack.enter_async_context(create_openai_client())
        decision_openai_client = await stack.enter_async_context(
            AsyncOpenAI(
                api_key=settings.openai_api_key.get_secret_value(),
                timeout=settings.agent_openai_timeout,
                max_retries=settings.agent_openai_max_retries,
            )
        )
        sessionmaker = create_sessionmaker(engine)

        async with sessionmaker() as session:
            catalog = await load_corpus_catalog(session)
            risk_store = await load_risk_reference_store(
                session, catalog.default_version
            )

        register_tools(server, catalog)

        yield {
            "state": ServerState(
                catalog=catalog,
                sessionmaker=sessionmaker,
                embedder=OpenAIQueryEmbedder(openai_client),
                decision_model=create_decision_model(decision_openai_client),
                risk_store=risk_store,
            )
        }


mcp = FastMCP(
    "eu-ai-act",
    lifespan=server_lifespan,
    on_duplicate="replace",
    cache_ttl=settings.mcp_tools_cache_ttl,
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
