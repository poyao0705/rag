import argparse
from collections.abc import AsyncGenerator, Callable, Sequence
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from typing import Annotated, Self

from fastmcp import Context, FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.middleware import CallNext, Middleware, MiddlewareContext
from fastmcp.tools import Tool, ToolResult
from mcp import types as mcp_types
from mcp.shared.exceptions import MCPError
from openai import APIError, AsyncOpenAI
from pydantic import Field, StringConstraints
from pydantic_ai.exceptions import ModelAPIError
from pydantic_ai.models.openai_decisions import OpenAIDecisionsModel
from pydantic_ai.providers.openai import OpenAIProvider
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
    load_risk_reference_store,
)
from rag_core.config import settings
from rag_core.db import create_db_engine, create_sessionmaker
from rag_core.documents.models import Act, Provision, to_provision_document
from rag_core.documents.retrieval.contracts import (
    NonEmptyStr,
    QueryEmbedder,
    RetrievalRequest,
    RetrievedChunk,
)
from rag_core.documents.retrieval.hybrid import HybridRetriever
from rag_core.documents.schemas import (
    ProvisionDocument,
    SectionType,
    build_eli_id,
)
from rag_core.embeddings import OpenAIQueryEmbedder, create_openai_client
from rag_core.logging import setup_logging

DEFAULT_SEARCH_TOP_K = 10
UPSTREAM_API_ERRORS: tuple[type[Exception], ...] = (ModelAPIError, APIError)

SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]


class UpstreamErrorMiddleware(Middleware):
    async def on_call_tool(
        self,
        context: MiddlewareContext[mcp_types.CallToolRequestParams],
        call_next: CallNext[mcp_types.CallToolRequestParams, ToolResult],
    ) -> ToolResult:
        try:
            return await call_next(context)
        except ToolError as exc:
            if isinstance(exc.__cause__, UPSTREAM_API_ERRORS):
                raise MCPError(
                    code=mcp_types.INTERNAL_ERROR,
                    message=str(exc),
                ) from exc.__cause__
            raise


@dataclass(frozen=True)
class ServerState:
    catalog: CorpusCatalog
    sessionmaker: SessionFactory
    embedder: QueryEmbedder
    decision_model: DecisionClient
    risk_store: RiskReferenceStore

    @classmethod
    def from_context(cls, ctx: Context) -> Self:
        state = ctx.lifespan_context.get("state")
        if not isinstance(state, cls):
            raise ToolError("MCP server state is not initialized.")
        return state


async def search_ai_act(
    ctx: Context,
    query: NonEmptyStr,
    document_version: str | None = None,
    section_type: SectionType | None = None,
    chapter_number: str | None = None,
) -> list[RetrievedChunk]:
    """Search the EU AI Act."""
    state = ServerState.from_context(ctx)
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
    state = ServerState.from_context(ctx)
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
        try:
            return to_provision_document(provision, act)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc


async def classify_ai_risk(
    ctx: Context,
    use_case: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1),
        Field(
            description=(
                "Concrete description of the AI system, its intended purpose, "
                "and deployment context to assess under the EU AI Act."
            ),
        ),
    ],
) -> RiskClassification:
    """Assess an AI use case description against the EU AI Act risk tiers
    (prohibited, high_risk, limited_risk, minimal_risk), returning the
    category, calibrated confidence score, tier probabilities, and supporting
    legislative citations.
    """
    state = ServerState.from_context(ctx)
    return await classify_use_case(use_case, state.risk_store, state.decision_model)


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


def register_tools(server: FastMCP, catalog: CorpusCatalog) -> None:
    server.add_tool(build_search_tool(catalog))
    server.add_tool(build_get_provision_tool(catalog))
    server.add_tool(Tool.from_function(classify_ai_risk))


@asynccontextmanager
async def server_lifespan(server: FastMCP) -> AsyncGenerator[dict[str, ServerState]]:
    setup_logging(env_id=settings.env_id, log_level=settings.log_level)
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
            if not catalog.versions:
                raise RuntimeError(
                    "Corpus catalog is empty; run ingestion before starting the MCP server."
                )
            risk_store = await load_risk_reference_store(
                session, catalog.default_version
            )
            if not risk_store.is_ready:
                missing = ", ".join(risk_store.missing_eli_ids)
                raise RuntimeError(
                    f"Risk reference provisions missing from corpus: {missing}."
                )

        register_tools(server, catalog)

        yield {
            "state": ServerState(
                catalog=catalog,
                sessionmaker=sessionmaker,
                embedder=OpenAIQueryEmbedder(openai_client),
                decision_model=OpenAIDecisionsModel(
                    settings.agent_model,
                    provider=OpenAIProvider(openai_client=decision_openai_client),
                ),
                risk_store=risk_store,
            )
        }


mcp = FastMCP(
    "eu-ai-act",
    lifespan=server_lifespan,
    cache_ttl=settings.mcp_tools_cache_ttl,
    middleware=[UpstreamErrorMiddleware()],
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
