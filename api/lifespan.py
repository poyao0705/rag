from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack, asynccontextmanager
from typing import TypedDict

import httpx
from fastapi import FastAPI
from openai import AsyncOpenAI
from pydantic_ai.mcp import MCPToolset
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agents.agent import AgentDeps, create_mcp_toolset
from core.config import settings
from core.db import create_db_engine, create_sessionmaker
from core.embeddings import create_openai_client
from core.logging import setup_logging


class State(TypedDict):
    http_client: httpx.AsyncClient
    openai_client: AsyncOpenAI
    db_sessionmaker: async_sessionmaker[AsyncSession]
    mcp_toolset: MCPToolset[AgentDeps]


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[State]:
    env_id = settings.env_id
    setup_logging(env_id)

    async with AsyncExitStack() as stack:
        # Register DB engine cleanup (runs on shutdown in reverse order)
        engine = create_db_engine()
        stack.push_async_callback(engine.dispose)

        # Enter async clients without nesting
        http_client = await stack.enter_async_context(httpx.AsyncClient(timeout=10.0))
        openai_client = await stack.enter_async_context(create_openai_client())
        mcp_toolset = await stack.enter_async_context(
            create_mcp_toolset(settings.mcp_server_url)
        )
        yield {
            "http_client": http_client,
            "openai_client": openai_client,
            "db_sessionmaker": create_sessionmaker(engine),
            "mcp_toolset": mcp_toolset,
        }
