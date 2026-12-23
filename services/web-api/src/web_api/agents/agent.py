import re
import time
from dataclasses import dataclass, field

import structlog
from fastmcp import FastMCP
from fastmcp.client import Client as FastMCPClient
from fastmcp.client.transports import ClientTransport
from mcp.client.caching import CacheConfig
from openai import AsyncOpenAI
from pydantic import ValidationError
from pydantic_ai import Agent, ModelRetry, RunContext, ToolReturn, UsageLimits
from pydantic_ai.mcp import CallToolFunc, MCPToolset, ToolResult
from pydantic_ai.messages import ToolReturnPart
from pydantic_ai.models.openai import OpenAIResponsesModel
from pydantic_ai.providers.openai import OpenAIProvider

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
        payload = payload.return_value

    items: list[object]
    if isinstance(payload, list):
        items = payload
    elif isinstance(payload, dict):
        result_val = payload.get("result")
        items = result_val if isinstance(result_val, list) else [payload]
    else:
        return []

    citations: list[Citation] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        raw_entries: list[object] = []
        singular = item.get("citation")
        if singular is not None:
            raw_entries.append(singular)
        plural = item.get("citations")
        if isinstance(plural, list):
            raw_entries.extend(plural)
        for raw in raw_entries:
            if isinstance(raw, Citation):
                citations.append(raw)
            elif isinstance(raw, dict):
                try:
                    citations.append(Citation.model_validate(raw))
                except ValidationError as exc:
                    logger.debug("invalid_citation_payload", error=str(exc))
    return citations


def _summarize_output(result: object, citations: list[Citation]) -> str:
    if isinstance(result, ToolReturn):
        result = result.return_value
    if citations:
        ids = [c.provision_id for c in citations]
        return f"{len(citations)} citation(s): provision_ids={ids[:10]}"
    return str(result)[:200]


async def process_mcp_tool_call(
    ctx: RunContext[AgentDeps],
    call_tool: CallToolFunc,
    name: str,
    tool_args: dict[str, object],
) -> ToolResult:
    start = time.perf_counter()
    try:
        result = await call_tool(name, tool_args)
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
    return result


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
    return MCPToolset(
        client,
        process_tool_call=process_mcp_tool_call,
        tool_error_behavior="retry",
        max_retries=settings.mcp_max_retries,
        cache_tools=False,
    )


model = OpenAIResponsesModel(
    settings.agent_model,
    provider=OpenAIProvider(
        openai_client=AsyncOpenAI(
            api_key=settings.openai_api_key.get_secret_value(),
            timeout=settings.agent_openai_timeout,
            max_retries=settings.agent_openai_max_retries,
        )
    ),
)

agent = Agent(
    model=model,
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
