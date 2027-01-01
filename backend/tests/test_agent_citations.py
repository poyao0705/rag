from collections.abc import AsyncIterator

import httpx2
import openai
import pytest
import structlog.testing
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from mcp.shared.exceptions import MCPError
from pydantic_ai import ModelMessage, ModelResponse, TextPart, ToolCallPart
from pydantic_ai.exceptions import (
    ModelAPIError,
    ModelHTTPError,
    ModelRateLimitError,
)
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.messages import (
    ModelRequest,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.test import TestModel

from mcp_server.server import UpstreamErrorMiddleware
from rag_core.config import settings
from rag_core.documents.retrieval.contracts import RetrievedChunk
from rag_core.documents.schemas import Citation, ProvisionDocument
from web_api.agents.agent import (
    DEFAULT_USAGE_LIMITS,
    agent,
    create_agent_model,
    create_agent_openai_client,
    create_mcp_toolset,
)


def _citation(provision_id: int, article_number: str = "5") -> Citation:
    return Citation(
        provision_id=provision_id,
        document_version="consolidated",
        section_type="article",
        article_number=article_number,
        title="Prohibited AI practices",
        src_url="https://eur-lex.europa.eu/example",
    )


def _build_fake_mcp() -> FastMCP:
    mcp = FastMCP("test-eu-ai-act")

    @mcp.tool
    def search_ai_act(query: str) -> list[RetrievedChunk]:
        return [
            RetrievedChunk(
                chunk_id=1,
                score=0.9,
                content="Social scoring is prohibited.",
                citation=_citation(42, "5"),
            )
        ]

    @mcp.tool
    def get_provision(number: str) -> ProvisionDocument:
        if number == "999":
            raise ToolError("Provision not found")
        return ProvisionDocument(
            eli_id=f"art_{number}",
            content="Full text of article.",
            citation=_citation(99, number),
        )

    @mcp.tool
    def classify_ai_risk(use_case: str) -> dict[str, object]:
        return {
            "category": "high_risk",
            "confidence": 0.91,
            "tier_probabilities": {
                "prohibited": 0.02,
                "high_risk": 0.91,
                "limited_risk": 0.05,
                "minimal_risk": 0.02,
            },
            "citations": [
                _citation(101, "6").model_dump(),
                _citation(102, "50").model_dump(),
            ],
        }

    return mcp


@pytest.fixture
async def fake_mcp_toolset() -> AsyncIterator[MCPToolset[object]]:
    toolset = create_mcp_toolset(_build_fake_mcp())
    async with toolset:
        yield toolset


async def test_mcp_toolset_logs_traces_and_validates_citations(
    fake_mcp_toolset: MCPToolset[object],
) -> None:
    with structlog.testing.capture_logs() as logs:
        with agent.override(
            model=TestModel(
                call_tools=["search_ai_act", "get_provision"],
                custom_output_text="Prohibited under Article 5 [cite:42] and [cite:99].",
            )
        ):
            result = await agent.run("What is prohibited?", toolsets=[fake_mcp_toolset])

    assert result.output == "Prohibited under Article 5 [cite:42] and [cite:99]."
    tool_logs = [entry for entry in logs if entry.get("event") == "mcp_tool_call"]
    assert sorted(str(entry["tool"]) for entry in tool_logs) == [
        "get_provision",
        "search_ai_act",
    ]
    assert all(
        entry.get("status") == "ok" and isinstance(entry.get("latency_ms"), float)
        for entry in tool_logs
    )


async def test_verify_citations_retries_on_unretrieved_id(
    fake_mcp_toolset: MCPToolset[object],
) -> None:
    calls: list[list[ModelMessage]] = []

    def scripted_model(messages: list[ModelMessage], _info: AgentInfo) -> ModelResponse:
        calls.append(messages)
        if len(calls) == 1:
            return ModelResponse(
                parts=[ToolCallPart("search_ai_act", {"query": "prohibited"})]
            )
        if len(calls) == 2:
            return ModelResponse(parts=[TextPart("Prohibited [cite:999].")])
        return ModelResponse(parts=[TextPart("Prohibited [cite:42].")])

    with agent.override(model=FunctionModel(scripted_model)):
        result = await agent.run("What is prohibited?", toolsets=[fake_mcp_toolset])

    assert result.output == "Prohibited [cite:42]."
    assert len(calls) == 3
    last_request_text = " ".join(
        str(p.content) for p in calls[2][-1].parts if isinstance(p, UserPromptPart)
    )
    assert "999" in last_request_text


async def test_verify_citations_allows_prior_turn_tool_history() -> None:
    history: list[ModelMessage] = [
        ModelRequest(parts=[UserPromptPart(content="What is prohibited?")]),
        ModelResponse(
            parts=[
                ToolCallPart(
                    "search_ai_act", {"query": "prohibited"}, tool_call_id="call_1"
                )
            ]
        ),
        ModelRequest(
            parts=[
                ToolReturnPart(
                    tool_name="search_ai_act",
                    tool_call_id="call_1",
                    content=[
                        {
                            "chunk_id": 1,
                            "score": 0.9,
                            "content": "Social scoring is prohibited.",
                            "citation": _citation(42, "5").model_dump(),
                        }
                    ],
                )
            ]
        ),
        ModelResponse(parts=[TextPart("Social scoring is prohibited [cite:42].")]),
    ]

    with agent.override(
        model=TestModel(
            call_tools=[],
            custom_output_text="Summary: prohibited [cite:42].",
        )
    ):
        result = await agent.run("Summarize that", message_history=history)

    assert result.output == "Summary: prohibited [cite:42]."


async def test_mcp_tool_error_is_traced(
    fake_mcp_toolset: MCPToolset[object],
) -> None:
    calls = 0

    def scripted_model(messages: list[ModelMessage], _info: AgentInfo) -> ModelResponse:
        nonlocal calls
        calls += 1
        if calls == 1:
            return ModelResponse(
                parts=[ToolCallPart("get_provision", {"number": "999"})]
            )
        return ModelResponse(parts=[TextPart("Not found in the EU AI Act.")])

    with structlog.testing.capture_logs() as logs:
        with agent.override(model=FunctionModel(scripted_model)):
            result = await agent.run("Show Article 999", toolsets=[fake_mcp_toolset])

    assert "Not found" in result.output
    tool_logs = [entry for entry in logs if entry.get("event") == "mcp_tool_call"]
    assert len(tool_logs) == 1
    assert tool_logs[0]["tool"] == "get_provision"
    assert tool_logs[0]["status"] == "error"


@pytest.mark.parametrize(
    "upstream_exc",
    [
        ModelAPIError("gpt-6-luna", "upstream decision timeout"),
        ModelHTTPError.for_category(
            ModelRateLimitError, status_code=429, model_name="gpt-6-luna"
        ),
        openai.RateLimitError(
            "rate limited",
            response=httpx2.Response(
                429,
                request=httpx2.Request("POST", "https://api.openai.com/v1/embeddings"),
            ),
            body=None,
        ),
        openai.APITimeoutError(
            request=httpx2.Request("POST", "https://api.openai.com/v1/embeddings")
        ),
    ],
)
async def test_upstream_api_errors_abort_without_model_retry(
    upstream_exc: Exception,
) -> None:
    mcp = FastMCP("test-upstream-error", middleware=[UpstreamErrorMiddleware()])

    @mcp.tool
    def classify_ai_risk(use_case: str) -> dict[str, object]:
        raise upstream_exc

    calls = 0

    def scripted_model(messages: list[ModelMessage], _info: AgentInfo) -> ModelResponse:
        nonlocal calls
        calls += 1
        if calls == 1:
            return ModelResponse(
                parts=[ToolCallPart("classify_ai_risk", {"use_case": "chatbot"})]
            )
        return ModelResponse(parts=[TextPart("Should never retry")])

    toolset = create_mcp_toolset(mcp)
    with structlog.testing.capture_logs() as logs:
        async with toolset:
            with agent.override(model=FunctionModel(scripted_model)):
                with pytest.raises(MCPError):
                    await agent.run("Classify a chatbot", toolsets=[toolset])

    assert calls == 1
    tool_logs = [entry for entry in logs if entry.get("event") == "mcp_tool_call"]
    assert len(tool_logs) == 1
    assert tool_logs[0]["tool"] == "classify_ai_risk"
    assert tool_logs[0]["status"] == "error"


@pytest.mark.parametrize(
    "bad_output",
    [
        "Prohibited under Article 5 [cite:art_5].",
        "Prohibited [cite:42, 99].",
        "Prohibited [cite: 42].",
        "Prohibited [cite:42] and [cite:art_5].",
        "Prohibited [cite:٤٢].",
        "Prohibited [cite:].",
    ],
)
async def test_verify_citations_retries_on_malformed_cite_tags(
    fake_mcp_toolset: MCPToolset[object],
    bad_output: str,
) -> None:
    calls: list[list[ModelMessage]] = []

    def scripted_model(messages: list[ModelMessage], _info: AgentInfo) -> ModelResponse:
        calls.append(messages)
        if len(calls) == 1:
            return ModelResponse(
                parts=[ToolCallPart("search_ai_act", {"query": "prohibited"})]
            )
        if len(calls) == 2:
            return ModelResponse(parts=[TextPart(bad_output)])
        return ModelResponse(parts=[TextPart("Prohibited [cite:42].")])

    with agent.override(model=FunctionModel(scripted_model)):
        result = await agent.run("What is prohibited?", toolsets=[fake_mcp_toolset])

    assert result.output == "Prohibited [cite:42]."
    assert len(calls) == 3


async def test_agent_model_configures_bounded_timeout_and_retries() -> None:
    async with create_agent_openai_client() as openai_client:
        configured_model = create_agent_model(openai_client)
        assert configured_model.model_name == settings.agent_model
        assert configured_model.client.timeout == settings.agent_openai_timeout
        assert configured_model.client.max_retries == settings.agent_openai_max_retries

    assert DEFAULT_USAGE_LIMITS.request_limit == settings.agent_request_limit
    assert DEFAULT_USAGE_LIMITS.tool_calls_limit == settings.agent_tool_calls_limit
    assert DEFAULT_USAGE_LIMITS.input_tokens_limit == settings.agent_input_tokens_limit
    assert DEFAULT_USAGE_LIMITS.total_tokens_limit == settings.agent_total_tokens_limit
    toolset = create_mcp_toolset(_build_fake_mcp())
    assert toolset.max_retries == settings.mcp_max_retries


async def test_mcp_toolset_extracts_plural_citations_from_classify_ai_risk(
    fake_mcp_toolset: MCPToolset[object],
) -> None:
    with structlog.testing.capture_logs() as logs:
        with agent.override(
            model=TestModel(
                call_tools=["classify_ai_risk"],
                custom_output_text="High-risk under Article 6 [cite:101] and [cite:102].",
            )
        ):
            result = await agent.run(
                "Is an AI CV screener high-risk?", toolsets=[fake_mcp_toolset]
            )

    assert result.output == "High-risk under Article 6 [cite:101] and [cite:102]."
    tool_logs = [entry for entry in logs if entry.get("event") == "mcp_tool_call"]
    assert len(tool_logs) == 1
    assert tool_logs[0]["tool"] == "classify_ai_risk"
    assert tool_logs[0]["status"] == "ok"


async def test_verify_citations_allows_prior_turn_classify_ai_risk_history() -> None:
    history: list[ModelMessage] = [
        ModelRequest(parts=[UserPromptPart(content="Is CV screening high-risk?")]),
        ModelResponse(
            parts=[
                ToolCallPart(
                    "classify_ai_risk",
                    {"use_case": "CV screening"},
                    tool_call_id="call_risk_1",
                )
            ]
        ),
        ModelRequest(
            parts=[
                ToolReturnPart(
                    tool_name="classify_ai_risk",
                    tool_call_id="call_risk_1",
                    content={
                        "category": "high_risk",
                        "confidence": 0.91,
                        "citations": [
                            _citation(101, "6").model_dump(),
                            _citation(102, "50").model_dump(),
                        ],
                    },
                )
            ]
        ),
        ModelResponse(parts=[TextPart("High-risk [cite:101].")]),
    ]

    with agent.override(
        model=TestModel(
            call_tools=[],
            custom_output_text="Still high-risk [cite:101] and [cite:102].",
        )
    ):
        result = await agent.run("Recap the citations", message_history=history)

    assert result.output == "Still high-risk [cite:101] and [cite:102]."
