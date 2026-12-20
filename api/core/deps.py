from collections.abc import AsyncGenerator
from typing import Annotated

import httpx
from fastapi import Depends, Request
from openai import AsyncOpenAI
from pydantic_ai.mcp import MCPToolset
from sqlalchemy.ext.asyncio import AsyncSession

from agents.agent import AgentDeps
from core.embeddings import OpenAIQueryEmbedder


def get_http_client(request: Request) -> httpx.AsyncClient:
    return request.state.http_client


def get_openai_client(request: Request) -> AsyncOpenAI:
    return request.state.openai_client


def get_mcp_toolset(request: Request) -> MCPToolset[AgentDeps]:
    return request.state.mcp_toolset


async def get_db_session(request: Request) -> AsyncGenerator[AsyncSession]:
    async with request.state.db_sessionmaker() as session:
        yield session


HttpClientDep = Annotated[httpx.AsyncClient, Depends(get_http_client)]
OpenAIClientDep = Annotated[AsyncOpenAI, Depends(get_openai_client)]
McpToolsetDep = Annotated[MCPToolset[AgentDeps], Depends(get_mcp_toolset)]
DbSessionDep = Annotated[AsyncSession, Depends(get_db_session)]


def get_query_embedder(client: OpenAIClientDep) -> OpenAIQueryEmbedder:
    return OpenAIQueryEmbedder(client)


QueryEmbedderDep = Annotated[OpenAIQueryEmbedder, Depends(get_query_embedder)]
