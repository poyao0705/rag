from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack, asynccontextmanager
from typing import TypedDict

import httpx
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.db import create_db_engine, create_sessionmaker


class State(TypedDict):
    http_client: httpx.AsyncClient
    db_sessionmaker: async_sessionmaker[AsyncSession]


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[State]:
    async with AsyncExitStack() as stack:
        # Register DB engine cleanup (runs on shutdown in reverse order)
        engine = create_db_engine()
        stack.push_async_callback(engine.dispose)

        # Enter HTTPX context without nesting
        http_client = await stack.enter_async_context(httpx.AsyncClient(timeout=10.0))
        yield {
            "http_client": http_client,
            "db_sessionmaker": create_sessionmaker(engine),
        }
