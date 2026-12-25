import asyncio

import pytest
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from pydantic_ai import (
    ModelMessage,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturn,
)
from pydantic_ai.messages import (
    ModelRequest,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.test import TestModel
from pydantic_ai.ui.vercel_ai.response_types import DataChunk

from rag_core.config import settings
from rag_core.documents.retrieval.contracts import RetrievedChunk
from rag_core.documents.schemas import Citation, ProvisionDocument
from web_api.agents.agent import (
    DEFAULT_USAGE_LIMITS,
    AgentDeps,
    _attach_citations_chunk,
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


def test_mcp_toolset_records_citations_and_traces() -> None:
    async def run() -> AgentDeps:
        deps = AgentDeps()
        toolset = create_mcp_toolset(_build_fake_mcp())
        async with toolset:
            with agent.override(
                model=TestModel(
                    call_tools=["search_ai_act", "get_provision"],
                    custom_output_text="Prohibited under Article 5 [cite:42] and [cite:99].",
                )
            ):
                await agent.run("What is prohibited?", deps=deps, toolsets=[toolset])
        return deps

    deps = asyncio.run(run())
    assert set(deps.retrieved_citations) == {42, 99}
    assert sorted(t.tool_name for t in deps.traces) == [
        "get_provision",
        "search_ai_act",
    ]
    assert all(t.status == "ok" and t.latency_ms >= 0 for t in deps.traces)


def test_verify_citations_retries_on_unretrieved_id() -> None:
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

    async def run() -> tuple[str, AgentDeps]:
        deps = AgentDeps()
        toolset = create_mcp_toolset(_build_fake_mcp())
        async with toolset:
            with agent.override(model=FunctionModel(scripted_model)):
                result = await agent.run(
                    "What is prohibited?", deps=deps, toolsets=[toolset]
                )
        return result.output, deps

    output, deps = asyncio.run(run())
    assert output == "Prohibited [cite:42]."
    assert len(calls) == 3
    last_request_text = " ".join(
        str(p.content) for p in calls[2][-1].parts if isinstance(p, UserPromptPart)
    )
    assert "999" in last_request_text
    assert set(deps.retrieved_citations) == {42}


def test_verify_citations_allows_prior_turn_tool_history() -> None:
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

    async def run() -> tuple[str, AgentDeps]:
        deps = AgentDeps()
        with agent.override(
            model=TestModel(
                call_tools=[],
                custom_output_text="Summary: prohibited [cite:42].",
            )
        ):
            result = await agent.run(
                "Summarize that", deps=deps, message_history=history
            )
        return result.output, deps

    output, deps = asyncio.run(run())
    assert output == "Summary: prohibited [cite:42]."
    assert 42 in deps.retrieved_citations


def test_mcp_tool_error_is_traced() -> None:
    calls = 0

    def scripted_model(messages: list[ModelMessage], _info: AgentInfo) -> ModelResponse:
        nonlocal calls
        calls += 1
        if calls == 1:
            return ModelResponse(
                parts=[ToolCallPart("get_provision", {"number": "999"})]
            )
        return ModelResponse(parts=[TextPart("Not found in the EU AI Act.")])

    async def run() -> tuple[str, AgentDeps]:
        deps = AgentDeps()
        toolset = create_mcp_toolset(_build_fake_mcp())
        async with toolset:
            with agent.override(model=FunctionModel(scripted_model)):
                result = await agent.run(
                    "Show Article 999", deps=deps, toolsets=[toolset]
                )
        return result.output, deps

    output, deps = asyncio.run(run())
    assert "Not found" in output
    assert len(deps.traces) == 1
    assert deps.traces[0].tool_name == "get_provision"
    assert deps.traces[0].status == "error"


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
def test_verify_citations_retries_on_malformed_cite_tags(bad_output: str) -> None:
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

    async def run() -> str:
        deps = AgentDeps()
        toolset = create_mcp_toolset(_build_fake_mcp())
        async with toolset:
            with agent.override(model=FunctionModel(scripted_model)):
                result = await agent.run(
                    "What is prohibited?", deps=deps, toolsets=[toolset]
                )
        return result.output

    assert asyncio.run(run()) == "Prohibited [cite:42]."
    assert len(calls) == 3


def test_agent_model_configures_bounded_timeout_and_retries() -> None:
    async def _run() -> None:
        async with create_agent_openai_client() as openai_client:
            configured_model = create_agent_model(openai_client)
            assert configured_model.model_name == settings.agent_model
            assert configured_model.client.timeout == settings.agent_openai_timeout
            assert (
                configured_model.client.max_retries == settings.agent_openai_max_retries
            )

    asyncio.run(_run())
    assert DEFAULT_USAGE_LIMITS.tool_calls_limit == settings.agent_tool_calls_limit
    toolset = create_mcp_toolset(_build_fake_mcp())
    assert toolset.max_retries == settings.mcp_max_retries


def test_mcp_toolset_extracts_plural_citations_from_classify_ai_risk() -> None:
    async def run() -> tuple[str, AgentDeps]:
        deps = AgentDeps()
        toolset = create_mcp_toolset(_build_fake_mcp())
        async with toolset:
            with agent.override(
                model=TestModel(
                    call_tools=["classify_ai_risk"],
                    custom_output_text="High-risk under Article 6 [cite:101] and [cite:102].",
                )
            ):
                result = await agent.run(
                    "Is an AI CV screener high-risk?", deps=deps, toolsets=[toolset]
                )
        return result.output, deps

    output, deps = asyncio.run(run())
    assert output == "High-risk under Article 6 [cite:101] and [cite:102]."
    assert set(deps.retrieved_citations) == {101, 102}
    assert len(deps.traces) == 1
    assert deps.traces[0].tool_name == "classify_ai_risk"
    assert deps.traces[0].status == "ok"


def test_verify_citations_allows_prior_turn_classify_ai_risk_history() -> None:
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

    async def run() -> tuple[str, AgentDeps]:
        deps = AgentDeps()
        with agent.override(
            model=TestModel(
                call_tools=[],
                custom_output_text="Still high-risk [cite:101] and [cite:102].",
            )
        ):
            result = await agent.run(
                "Recap the citations", deps=deps, message_history=history
            )
        return result.output, deps

    output, deps = asyncio.run(run())
    assert output == "Still high-risk [cite:101] and [cite:102]."
    assert {101, 102}.issubset(deps.retrieved_citations)


def test_attach_citations_chunk_preserves_existing_tool_return_fields_and_metadata() -> (
    None
):
    existing_chunk = DataChunk(type="data-custom", id="c1", data={"ok": True})
    original = ToolReturn(
        return_value={"citation": _citation(42, "5").model_dump()},
        content=["extra"],
        metadata=[existing_chunk],
        tools=["deferred_tool"],
    )

    wrapped = _attach_citations_chunk(
        original, "call-42", [_citation(42, "5"), _citation(42, "5")]
    )

    assert isinstance(wrapped, ToolReturn)
    assert wrapped.return_value == original.return_value
    assert wrapped.content == ["extra"]
    assert wrapped.tools == ["deferred_tool"]
    assert isinstance(wrapped.metadata, list)
    assert len(wrapped.metadata) == 2
    assert wrapped.metadata[0] == existing_chunk
    assert wrapped.metadata[1] == DataChunk(
        type="data-citations",
        id="call-42",
        data=[_citation(42, "5").model_dump(mode="json")],
    )


def test_attach_citations_chunk_preserves_dict_tool_return_metadata() -> None:
    mcp_app_metadata = {"mcp_app": {"uri": "ui://example"}}
    original = ToolReturn(
        return_value={"citation": _citation(42, "5").model_dump()},
        metadata=mcp_app_metadata,
    )

    wrapped = _attach_citations_chunk(original, "call-42", [_citation(42, "5")])

    assert wrapped is original
    assert isinstance(wrapped, ToolReturn)
    assert wrapped.metadata == mcp_app_metadata
