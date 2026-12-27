import asyncio
import json
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastmcp import FastMCP
from mcp.client.caching import CacheConfig
from mcp.shared.exceptions import MCPError
from pydantic_ai import ModelMessage
from pydantic_ai.exceptions import ModelAPIError
from pydantic_ai.models.function import (
    AgentInfo,
    DeltaToolCall,
    DeltaToolCalls,
    FunctionModel,
)
from pydantic_ai.models.test import TestModel
from sqlalchemy.exc import OperationalError

from mcp_server.server import UpstreamErrorMiddleware
from rag_core.config import Settings
from rag_core.documents.models import Act, Provision
from rag_core.documents.retrieval.contracts import RetrievedChunk
from rag_core.documents.schemas import Citation
from web_api.agents.agent import create_mcp_toolset
from web_api.deps import get_agent_model, get_db_session, get_mcp_toolset
from web_api.main import app


class _FakeDbResult:
    def __init__(self, first_row: Any = None) -> None:
        self._first_row = first_row

    def first(self) -> Any:
        return self._first_row


class _FakeDbSession:
    def __init__(
        self,
        *,
        first_row: Any = None,
        scalar_error: Exception | None = None,
    ) -> None:
        self._first_row = first_row
        self._scalar_error = scalar_error

    async def scalar(self, stmt: Any) -> int:
        if self._scalar_error is not None:
            raise self._scalar_error
        return 1

    async def execute(self, stmt: Any) -> _FakeDbResult:
        return _FakeDbResult(first_row=self._first_row)


def _build_fake_mcp() -> FastMCP:
    mcp = FastMCP("test-api-mcp")

    @mcp.tool
    def search_ai_act(query: str) -> list[RetrievedChunk]:
        return [
            RetrievedChunk(
                chunk_id=1,
                score=0.95,
                content="Social scoring is prohibited.",
                citation=Citation(
                    provision_id=42,
                    document_version="consolidated",
                    section_type="article",
                    article_number="5",
                    title="Prohibited AI practices",
                    src_url="https://eur-lex.europa.eu/example",
                ),
            )
        ]

    @mcp.tool
    def get_provision(number: str) -> str:
        return f"Article {number}"

    return mcp


def test_health_returns_200_with_live_mcp_tool_count() -> None:
    async def _run() -> None:
        toolset = create_mcp_toolset(_build_fake_mcp())
        async with toolset:
            app.dependency_overrides[get_mcp_toolset] = lambda: toolset
            app.dependency_overrides[get_db_session] = lambda: _FakeDbSession()
            try:
                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(
                    transport=transport, base_url="http://test"
                ) as client:
                    response = await client.get("/health")
            finally:
                app.dependency_overrides.pop(get_mcp_toolset, None)
                app.dependency_overrides.pop(get_db_session, None)

        assert response.status_code == 200
        assert response.json() == {
            "status": "ok",
            "mcp_ok": True,
            "db_ok": True,
            "mcp_tools": 2,
        }

    asyncio.run(_run())


@pytest.mark.parametrize(
    "exc",
    [
        MCPError(code=-32000, message="Connection closed"),
        RuntimeError("Client failed to connect"),
    ],
)
def test_health_returns_503_when_mcp_probe_fails(exc: Exception) -> None:
    class FailingClient:
        async def list_tools(self, *, cache_mode: str = "use") -> list[Any]:
            assert cache_mode == "bypass"
            raise exc

    fake_toolset = SimpleNamespace(client=FailingClient())

    async def _run() -> None:
        app.dependency_overrides[get_mcp_toolset] = lambda: fake_toolset
        app.dependency_overrides[get_db_session] = lambda: _FakeDbSession()
        try:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test"
            ) as client:
                response = await client.get("/health")
        finally:
            app.dependency_overrides.pop(get_mcp_toolset, None)
            app.dependency_overrides.pop(get_db_session, None)

        assert response.status_code == 503
        assert response.json() == {
            "status": "error",
            "mcp_ok": False,
            "db_ok": True,
        }

    asyncio.run(_run())


def test_health_returns_503_when_db_probe_fails() -> None:
    async def _run() -> None:
        toolset = create_mcp_toolset(_build_fake_mcp())
        async with toolset:
            app.dependency_overrides[get_mcp_toolset] = lambda: toolset
            app.dependency_overrides[get_db_session] = lambda: _FakeDbSession(
                scalar_error=OperationalError("SELECT 1", {}, Exception("db down"))
            )
            try:
                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(
                    transport=transport, base_url="http://test"
                ) as client:
                    response = await client.get("/health")
            finally:
                app.dependency_overrides.pop(get_mcp_toolset, None)
                app.dependency_overrides.pop(get_db_session, None)

        assert response.status_code == 503
        assert response.json() == {
            "status": "error",
            "mcp_ok": True,
            "db_ok": False,
        }

    asyncio.run(_run())


def test_get_provision_by_id_returns_document_404_and_422() -> None:
    act = Act(
        id=1,
        version="consolidated",
        content_hash="abc",
        src_url="https://eur-lex.europa.eu/ai-act",
        celex_id="02024R1689",
    )
    provision = Provision(
        id=313,
        act_id=1,
        eli_id="art_6",
        section_type="article",
        article_number="6",
        chapter_number="III",
        chapter_title="HIGH-RISK AI SYSTEMS",
        section_number="1",
        section_title="Classification of AI systems as high-risk",
        title="Classification rules for high-risk AI systems",
        content="Full unchunked statutory text of Article 6.",
    )

    async def _run() -> None:
        app.dependency_overrides[get_db_session] = lambda: _FakeDbSession(
            first_row=(provision, act)
        )
        try:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test"
            ) as client:
                ok_response = await client.get("/api/provisions/313")
                bad_id_response = await client.get("/api/provisions/0")
                overflow_id_response = await client.get("/api/provisions/2147483648")

                app.dependency_overrides[get_db_session] = lambda: _FakeDbSession(
                    first_row=None
                )
                missing_response = await client.get("/api/provisions/999999")
        finally:
            app.dependency_overrides.pop(get_db_session, None)

        assert ok_response.status_code == 200
        body = ok_response.json()
        assert body["eli_id"] == "art_6"
        assert body["content"] == "Full unchunked statutory text of Article 6."
        assert body["chapter_title"] == "HIGH-RISK AI SYSTEMS"
        assert body["citation"] == {
            "provision_id": 313,
            "document_version": "consolidated",
            "section_type": "article",
            "article_number": "6",
            "annex_number": None,
            "recital_number": None,
            "chapter_number": "III",
            "title": "Classification rules for high-risk AI systems",
            "src_url": "https://eur-lex.europa.eu/ai-act",
        }
        assert bad_id_response.status_code == 422
        assert overflow_id_response.status_code == 422
        assert missing_response.status_code == 404

    asyncio.run(_run())


def test_chats_endpoint_streams_verified_response() -> None:
    payload = {
        "trigger": "submit-message",
        "id": "chat-1",
        "messages": [
            {
                "id": "m1",
                "role": "user",
                "parts": [{"type": "text", "text": "What is prohibited?"}],
            }
        ],
    }

    async def _run() -> None:
        toolset = create_mcp_toolset(_build_fake_mcp())
        async with toolset:
            app.dependency_overrides[get_agent_model] = lambda: TestModel(
                call_tools=["search_ai_act"],
                custom_output_text="Prohibited [cite:42].",
            )
            app.dependency_overrides[get_mcp_toolset] = lambda: toolset
            try:
                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(
                    transport=transport, base_url="http://test"
                ) as client:
                    response = await client.post("/api/chats", json=payload)
            finally:
                app.dependency_overrides.pop(get_agent_model, None)
                app.dependency_overrides.pop(get_mcp_toolset, None)

        assert response.status_code == 200
        assert "text/event-stream" in response.headers["content-type"]
        deltas: list[str] = []
        for line in response.text.splitlines():
            if not line.startswith("data: "):
                continue
            raw_event = line.removeprefix("data: ")
            if raw_event == "[DONE]":
                continue
            event = json.loads(raw_event)
            if event.get("type") == "text-delta":
                deltas.append(event["delta"])
        assert "".join(deltas) == "Prohibited [cite:42]."

    asyncio.run(_run())


def test_chats_endpoint_emits_sse_error_without_retrying_upstream_api_error() -> None:
    payload = {
        "trigger": "submit-message",
        "id": "chat-err",
        "messages": [
            {
                "id": "m1",
                "role": "user",
                "parts": [{"type": "text", "text": "Classify a CV screener"}],
            }
        ],
    }
    mcp = FastMCP("test-api-upstream-error", middleware=[UpstreamErrorMiddleware()])

    tool_calls = 0

    @mcp.tool
    def classify_ai_risk(use_case: str) -> dict[str, object]:
        nonlocal tool_calls
        tool_calls += 1
        raise ModelAPIError("gpt-6-luna", "upstream decision timeout")

    model_calls = 0

    async def scripted_stream(
        messages: list[ModelMessage], _info: AgentInfo
    ) -> AsyncIterator[str | DeltaToolCalls]:
        nonlocal model_calls
        model_calls += 1
        if model_calls == 1:
            yield {
                0: DeltaToolCall(
                    name="classify_ai_risk",
                    json_args='{"use_case": "CV screener"}',
                )
            }
            return
        yield "Should never retry"

    async def _run() -> None:
        toolset = create_mcp_toolset(mcp)
        async with toolset:
            app.dependency_overrides[get_agent_model] = lambda: FunctionModel(
                stream_function=scripted_stream
            )
            app.dependency_overrides[get_mcp_toolset] = lambda: toolset
            try:
                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(
                    transport=transport, base_url="http://test"
                ) as client:
                    response = await client.post("/api/chats", json=payload)
            finally:
                app.dependency_overrides.pop(get_agent_model, None)
                app.dependency_overrides.pop(get_mcp_toolset, None)

        assert response.status_code == 200
        events = [
            json.loads(line.removeprefix("data: "))
            for line in response.text.splitlines()
            if line.startswith("data: ") and line != "data: [DONE]"
        ]
        error_events = [event for event in events if event.get("type") == "error"]
        assert len(error_events) == 1
        assert "upstream decision timeout" in error_events[0]["errorText"]
        assert model_calls == 1
        assert tool_calls == 1

    asyncio.run(_run())


def test_default_otel_endpoint_targets_phoenix() -> None:
    assert (
        Settings.model_fields["otel_exporter_otlp_endpoint"].default
        == "http://localhost:6006"
    )


def test_mcp_toolset_refreshes_tool_description_after_cache_ttl() -> None:
    now = 1000.0
    server = FastMCP("test-ttl-mcp", on_duplicate="replace", cache_ttl=60)

    @server.tool
    def search_ai_act(query: str) -> str:
        """Description v1"""
        return query

    async def _run() -> None:
        nonlocal now
        toolset = create_mcp_toolset(
            server,
            cache=CacheConfig(clock=lambda: now),
        )
        assert toolset.cache_tools is False
        async with toolset:
            initial = await toolset.list_tools()
            assert initial[0].description == "Description v1"

            @server.tool
            def search_ai_act(query: str) -> str:
                """Description v2"""
                return query

            now += 30.0
            cached = await toolset.list_tools()
            assert cached[0].description == "Description v1"

            now += 31.0
            refreshed = await toolset.list_tools()
            assert refreshed[0].description == "Description v2"

    asyncio.run(_run())


def test_health_bypasses_mcp_tool_list_cache() -> None:
    now = 1000.0
    server = FastMCP("test-health-bypass-mcp", on_duplicate="replace", cache_ttl=60)

    @server.tool
    def search_ai_act(query: str) -> str:
        return query

    async def _run() -> None:
        toolset = create_mcp_toolset(
            server,
            cache=CacheConfig(clock=lambda: now),
        )
        async with toolset:
            assert len(await toolset.list_tools()) == 1

            @server.tool
            def get_provision(number: str) -> str:
                return number

            assert len(await toolset.list_tools()) == 1

            app.dependency_overrides[get_mcp_toolset] = lambda: toolset
            app.dependency_overrides[get_db_session] = lambda: _FakeDbSession()
            try:
                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(
                    transport=transport, base_url="http://test"
                ) as client:
                    response = await client.get("/health")
            finally:
                app.dependency_overrides.pop(get_mcp_toolset, None)
                app.dependency_overrides.pop(get_db_session, None)

        assert response.status_code == 200
        assert response.json() == {
            "status": "ok",
            "mcp_ok": True,
            "db_ok": True,
            "mcp_tools": 2,
        }

    asyncio.run(_run())
