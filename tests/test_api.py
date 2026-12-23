import asyncio
import json
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastmcp import FastMCP
from mcp.client.caching import CacheConfig
from mcp.shared.exceptions import MCPError
from pydantic_ai.models.test import TestModel

from rag_core.config import Settings
from rag_core.documents.retrieval.contracts import RetrievedChunk
from rag_core.documents.schemas import Citation
from web_api.agents.agent import agent, create_mcp_toolset
from web_api.deps import get_mcp_toolset
from web_api.main import app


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
            try:
                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(
                    transport=transport, base_url="http://test"
                ) as client:
                    response = await client.get("/health")
            finally:
                app.dependency_overrides.pop(get_mcp_toolset, None)

        assert response.status_code == 200
        assert response.json() == {"status": "ok", "mcp_ok": True, "mcp_tools": 2}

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
        try:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test"
            ) as client:
                response = await client.get("/health")
        finally:
            app.dependency_overrides.pop(get_mcp_toolset, None)

        assert response.status_code == 503
        assert response.json() == {"status": "error", "mcp_ok": False}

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
            app.dependency_overrides[get_mcp_toolset] = lambda: toolset
            try:
                with agent.override(
                    model=TestModel(
                        call_tools=["search_ai_act"],
                        custom_output_text="Prohibited [cite:42].",
                    )
                ):
                    transport = httpx.ASGITransport(app=app)
                    async with httpx.AsyncClient(
                        transport=transport, base_url="http://test"
                    ) as client:
                        response = await client.post("/api/chats", json=payload)
            finally:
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
            try:
                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(
                    transport=transport, base_url="http://test"
                ) as client:
                    response = await client.get("/health")
            finally:
                app.dependency_overrides.pop(get_mcp_toolset, None)

        assert response.status_code == 200
        assert response.json() == {"status": "ok", "mcp_ok": True, "mcp_tools": 2}

    asyncio.run(_run())
