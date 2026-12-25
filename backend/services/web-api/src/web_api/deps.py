from collections.abc import AsyncGenerator
from typing import Annotated

from fastapi import Depends, Request
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.models import Model
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from web_api.agents.agent import AgentDeps


def get_agent_model(request: Request) -> Model:
    model = request.state.agent_model
    if not isinstance(model, Model):
        raise TypeError("agent_model is not initialized on request.state")
    return model


def get_mcp_toolset(request: Request) -> MCPToolset[AgentDeps]:
    toolset = request.state.mcp_toolset
    if not isinstance(toolset, MCPToolset):
        raise TypeError("mcp_toolset is not initialized on request.state")
    return toolset


async def get_db_session(request: Request) -> AsyncGenerator[AsyncSession]:
    sessionmaker = request.state.sessionmaker
    if not isinstance(sessionmaker, async_sessionmaker):
        raise TypeError("sessionmaker is not initialized on request.state")
    async with sessionmaker() as session:
        yield session


AgentModelDep = Annotated[Model, Depends(get_agent_model)]
McpToolsetDep = Annotated[MCPToolset[AgentDeps], Depends(get_mcp_toolset)]
DbSessionDep = Annotated[AsyncSession, Depends(get_db_session)]
