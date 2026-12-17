from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack, asynccontextmanager
from typing import TypedDict

import httpx
from fastapi import FastAPI
from openai import AsyncOpenAI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.config import settings
from core.db import create_db_engine, create_sessionmaker
from core.embeddings import create_openai_client
from core.logging import setup_logging


class State(TypedDict):
    http_client: httpx.AsyncClient
    openai_client: AsyncOpenAI
    db_sessionmaker: async_sessionmaker[AsyncSession]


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
        yield {
            "http_client": http_client,
            "openai_client": openai_client,
            "db_sessionmaker": create_sessionmaker(engine),
        }
