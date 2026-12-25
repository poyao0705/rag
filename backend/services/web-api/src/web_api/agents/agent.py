import re
import time
from dataclasses import dataclass, field, replace

import structlog
from fastmcp import FastMCP
from fastmcp.client import Client as FastMCPClient
from fastmcp.client.transports import ClientTransport
from mcp.client.caching import CacheConfig
from openai import AsyncOpenAI
from pydantic import ValidationError
from pydantic_ai import Agent, ModelRetry, RunContext, ToolReturn, UsageLimits
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.messages import ToolReturnPart
from pydantic_ai.models.openai import OpenAIResponsesModel
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.toolsets import ToolsetTool
from pydantic_ai.ui.vercel_ai.response_types import DataChunk

from rag_core.config import settings
from rag_core.documents.schemas import Citation

logger = structlog.get_logger()

CITE_PATTERN = re.compile(r"\[cite:([^\]]*)\]")

SYSTEM_INSTRUCTIONS = """\
You are an EU AI Act regulatory assistant.

Rules:
1. Ground every factual claim strictly in text returned by the MCP tools \
(`search_ai_act`, `get_provision`, and `classify_ai_risk`). Do not rely on \
ungrounded prior knowledge.
2. Cite the exact provision (Article, Annex, or Recital number), \
`document_version` (`consolidated` or `original`), and inline marker \
`[cite:<provision_id>]` (e.g. `Article 5 (consolidated) [cite:142]`) for every \
factual claim. Only use `provision_id` values present in tool results.
3. When a user names a specific article, annex, or recital — or when a search \
chunk looks relevant but incomplete — call `get_provision` to read the full text \
before answering.
4. If the retrieved EU AI Act text does not support answering the question \
(including out-of-scope questions), clearly refuse or state that there is \
insufficient evidence in the EU AI Act rather than guessing.
"""

DEFAULT_USAGE_LIMITS = UsageLimits(tool_calls_limit=settings.agent_tool_calls_limit)
DEFAULT_MCP_INIT_TIMEOUT = 5.0
DEFAULT_MCP_READ_TIMEOUT = 300.0

type MCPTarget = FastMCP | ClientTransport | str


@dataclass(frozen=True)
class ToolTrace:
    tool_name: str
    args: dict[str, object]
    status: str
    latency_ms: float
    output_summary: str


@dataclass
class AgentDeps:
    retrieved_citations: dict[int, Citation] = field(default_factory=dict)
    traces: list[ToolTrace] = field(default_factory=list)


def extract_citations(payload: object) -> list[Citation]:
    if isinstance(payload, ToolReturn):
        return extract_citations(payload.return_value)
    if isinstance(payload, list):
        return [c for item in payload for c in extract_citations(item)]
    if not isinstance(payload, dict):
        return []

    citations = extract_citations(payload.get("result"))
    for key in ("citation", "citations"):
        raw = payload.get(key)
        for entry in raw if isinstance(raw, list) else (raw,):
            if isinstance(entry, Citation | dict):
                try:
                    citations.append(Citation.model_validate(entry))
                except ValidationError as exc:
                    logger.debug("invalid_citation_payload", error=str(exc))
    return citations


def _dedupe_citations(citations: list[Citation]) -> list[Citation]:
    return list({citation.provision_id: citation for citation in citations}.values())


def _attach_citations_chunk(
    result: object,
    tool_call_id: str | None,
    citations: list[Citation],
) -> object:
    unique = _dedupe_citations(citations)
    if not unique:
        return result

    chunk = DataChunk(
        type="data-citations",
        id=tool_call_id,
        data=[citation.model_dump(mode="json") for citation in unique],
    )
    if isinstance(result, ToolReturn):
        existing = result.metadata
        if isinstance(existing, dict):
            logger.debug(
                "skip_data_citations_for_dict_metadata",
                tool_call_id=tool_call_id,
            )
            return result
        if existing is None:
            merged: object = [chunk]
        elif isinstance(existing, list | tuple):
            merged = [*existing, chunk]
        else:
            merged = [existing, chunk]
        return replace(result, metadata=merged)
    return ToolReturn(return_value=result, metadata=[chunk])


def _summarize_output(result: object, citations: list[Citation]) -> str:
    if isinstance(result, ToolReturn):
        result = result.return_value
    if citations:
        ids = [c.provision_id for c in citations]
        return f"{len(citations)} citation(s): provision_ids={ids[:10]}"
    return str(result)[:200]


class CitationMCPToolset(MCPToolset[AgentDeps]):
    async def call_tool(
        self,
        name: str,
        tool_args: dict[str, object],
        ctx: RunContext[AgentDeps],
        tool: ToolsetTool[AgentDeps],
    ) -> object:
        start = time.perf_counter()
        try:
            result = await super().call_tool(name, tool_args, ctx, tool)
        except Exception as exc:
            latency_ms = round((time.perf_counter() - start) * 1000, 2)
            summary = f"{type(exc).__name__}: {str(exc)[:200]}"
            ctx.deps.traces.append(
                ToolTrace(
                    tool_name=name,
                    args=tool_args,
                    status="error",
                    latency_ms=latency_ms,
                    output_summary=summary,
                )
            )
            logger.warning(
                "mcp_tool_call",
                tool=name,
                args=tool_args,
                status="error",
                latency_ms=latency_ms,
                error=summary,
            )
            raise

        latency_ms = round((time.perf_counter() - start) * 1000, 2)
        citations = extract_citations(result)
        for citation in citations:
            ctx.deps.retrieved_citations[citation.provision_id] = citation

        summary = _summarize_output(result, citations)
        ctx.deps.traces.append(
            ToolTrace(
                tool_name=name,
                args=tool_args,
                status="ok",
                latency_ms=latency_ms,
                output_summary=summary,
            )
        )
        logger.info(
            "mcp_tool_call",
            tool=name,
            args=tool_args,
            status="ok",
            latency_ms=latency_ms,
            output_summary=summary,
        )
        return _attach_citations_chunk(result, ctx.tool_call_id, citations)


def create_mcp_toolset(
    target: MCPTarget,
    *,
    cache: CacheConfig | bool = True,
) -> MCPToolset[AgentDeps]:
    client = FastMCPClient(
        target,
        cache=cache,
        init_timeout=DEFAULT_MCP_INIT_TIMEOUT,
        timeout=DEFAULT_MCP_READ_TIMEOUT,
    )
    return CitationMCPToolset(
        client,
        tool_error_behavior="retry",
        max_retries=settings.mcp_max_retries,
        cache_tools=False,
    )


def create_agent_openai_client() -> AsyncOpenAI:
    return AsyncOpenAI(
        api_key=settings.openai_api_key.get_secret_value(),
        timeout=settings.agent_openai_timeout,
        max_retries=settings.agent_openai_max_retries,
    )


def create_agent_model(openai_client: AsyncOpenAI) -> OpenAIResponsesModel:
    return OpenAIResponsesModel(
        settings.agent_model,
        provider=OpenAIProvider(openai_client=openai_client),
    )


agent = Agent(
    deps_type=AgentDeps,
    instructions=SYSTEM_INSTRUCTIONS,
)


@agent.output_validator
def verify_citations(ctx: RunContext[AgentDeps], output: str) -> str:
    raw_tags = CITE_PATTERN.findall(output)
    if not raw_tags:
        return output

    valid_ids = set(ctx.deps.retrieved_citations)
    for message in ctx.messages:
        for part in message.parts:
            if isinstance(part, ToolReturnPart):
                for citation in extract_citations(part.content):
                    ctx.deps.retrieved_citations.setdefault(
                        citation.provision_id, citation
                    )
                    valid_ids.add(citation.provision_id)

    valid_tags = {str(pid) for pid in valid_ids}
    invalid_tags = sorted({raw for raw in raw_tags if raw not in valid_tags})
    if invalid_tags:
        hint = (
            f"Valid retrieved provision_ids: {sorted(valid_ids)}."
            if valid_ids
            else "No provisions have been retrieved yet; call a tool first or refuse."
        )
        raise ModelRetry(
            f"Invalid or unretrieved citation tag(s): {invalid_tags}. "
            f"{hint} Use the exact format [cite:<provision_id>] with one integer per tag."
        )
    return output
