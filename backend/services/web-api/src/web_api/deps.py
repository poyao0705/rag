from typing import Annotated

from fastapi import Depends, Request
from pydantic_ai.mcp import MCPToolset

from web_api.agents.agent import AgentDeps


def get_mcp_toolset(request: Request) -> MCPToolset[AgentDeps]:
    toolset = request.state.mcp_toolset
    if not isinstance(toolset, MCPToolset):
        raise TypeError("mcp_toolset is not initialized on request.state")
    return toolset


McpToolsetDep = Annotated[MCPToolset[AgentDeps], Depends(get_mcp_toolset)]
