from collections.abc import AsyncGenerator
from typing import Annotated

import httpx
from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession


def get_http_client(request: Request) -> httpx.AsyncClient:
    return request.state.http_client


async def get_db_session(request: Request) -> AsyncGenerator[AsyncSession]:
    async with request.state.db_sessionmaker() as session:
        yield session


HttpClientDep = Annotated[httpx.AsyncClient, Depends(get_http_client)]
DbSessionDep = Annotated[AsyncSession, Depends(get_db_session)]
