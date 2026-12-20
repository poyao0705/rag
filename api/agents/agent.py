import re
import time
from dataclasses import dataclass, field
from typing import Any

import structlog
from pydantic import ValidationError
from pydantic_ai import Agent, ModelRetry, RunContext, ToolReturn, UsageLimits
from pydantic_ai.mcp import CallToolFunc, MCPToolset, ToolResult
from pydantic_ai.messages import ToolReturnPart
from pydantic_ai.models.openai import OpenAIResponsesModel
from pydantic_ai.providers.openai import OpenAIProvider

from core.config import settings
from documents.schemas import Citation

logger = structlog.get_logger()

CITE_PATTERN = re.compile(r"\[cite:(\d+)\]")

SYSTEM_INSTRUCTIONS = """\
You are an EU AI Act regulatory assistant.

Rules:
1. Ground every factual claim strictly in text returned by the MCP tools \
(`search_ai_act` and `get_provision`). Do not rely on ungrounded prior knowledge.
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

DEFAULT_USAGE_LIMITS = UsageLimits(tool_calls_limit=8)


@dataclass(frozen=True)
class ToolTrace:
    tool_name: str
    args: dict[str, Any]
    status: str
    latency_ms: float
    output_summary: str


@dataclass
class AgentDeps:
    retrieved_citations: dict[int, Citation] = field(default_factory=dict)
    traces: list[ToolTrace] = field(default_factory=list)


def extract_citations(payload: Any) -> list[Citation]:
    if isinstance(payload, ToolReturn):
        payload = payload.return_value

    items: list[Any]
    if isinstance(payload, list):
        items = payload
    elif isinstance(payload, dict):
        items = payload["result"] if isinstance(payload.get("result"), list) else [payload]
    else:
        return []

    citations: list[Citation] = []
    for item in items:
        raw = item.get("citation") if isinstance(item, dict) else None
        if isinstance(raw, Citation):
            citations.append(raw)
        elif isinstance(raw, dict):
            try:
                citations.append(Citation.model_validate(raw))
            except ValidationError:
                continue
    return citations


def _summarize_output(result: Any, citations: list[Citation]) -> str:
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
    tool_args: dict[str, Any],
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


def create_mcp_toolset(target: Any) -> MCPToolset[AgentDeps]:
    return MCPToolset(
        target,
        process_tool_call=process_mcp_tool_call,
        tool_error_behavior="retry",
        max_retries=2,
    )


model = OpenAIResponsesModel(
    "gpt-6-luna",
    provider=OpenAIProvider(api_key=settings.openai_api_key),
)

agent = Agent(
    model=model,
    deps_type=AgentDeps,
    instructions=SYSTEM_INSTRUCTIONS,
)


@agent.output_validator
def verify_citations(ctx: RunContext[AgentDeps], output: str) -> str:
    cited_ids = {int(match) for match in CITE_PATTERN.findall(output)}
    if not cited_ids:
        return output

    valid_ids = set(ctx.deps.retrieved_citations)
    # Include citations returned in earlier turns of the same conversation.
    for message in ctx.messages:
        for part in message.parts:
            if isinstance(part, ToolReturnPart):
                for citation in extract_citations(part.content):
                    ctx.deps.retrieved_citations.setdefault(
                        citation.provision_id, citation
                    )
                    valid_ids.add(citation.provision_id)

    invalid_ids = sorted(cited_ids - valid_ids)
    if invalid_ids:
        hint = (
            f"Valid retrieved provision_ids: {sorted(valid_ids)}."
            if valid_ids
            else "No provisions have been retrieved yet; call a tool first or refuse."
        )
        raise ModelRetry(
            f"You cited provision_id(s) not present in tool results: {invalid_ids}. "
            f"{hint} Only cite provision_id values returned by tools."
        )
    return output
