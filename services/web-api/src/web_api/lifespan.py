from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack, asynccontextmanager
from typing import TypedDict

from fastapi import FastAPI
from pydantic_ai.mcp import MCPToolset

from rag_core.config import settings
from rag_core.logging import setup_logging
from web_api.agents.agent import AgentDeps, create_mcp_toolset


class State(TypedDict):
    mcp_toolset: MCPToolset[AgentDeps]


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[State]:
    setup_logging(env_id=settings.env_id, log_level=settings.log_level)

    async with AsyncExitStack() as stack:
        mcp_toolset = await stack.enter_async_context(
            create_mcp_toolset(settings.mcp_server_url)
        )
        yield {"mcp_toolset": mcp_toolset}
