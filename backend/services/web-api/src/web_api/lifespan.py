from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack, asynccontextmanager
from typing import TypedDict

from fastapi import FastAPI
from pydantic_ai.mcp import MCPToolset
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from rag_core.config import settings
from rag_core.db import create_db_engine, create_sessionmaker
from rag_core.logging import setup_logging
from web_api.agents.agent import AgentDeps, create_mcp_toolset


class State(TypedDict):
    mcp_toolset: MCPToolset[AgentDeps]
    sessionmaker: async_sessionmaker[AsyncSession]


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[State]:
    setup_logging(env_id=settings.env_id, log_level=settings.log_level)

    async with AsyncExitStack() as stack:
        engine = create_db_engine()
        stack.push_async_callback(engine.dispose)
        sessionmaker = create_sessionmaker(engine)
        mcp_toolset = await stack.enter_async_context(
            create_mcp_toolset(settings.mcp_server_url)
        )
        yield {"mcp_toolset": mcp_toolset, "sessionmaker": sessionmaker}
