from fastapi import APIRouter, Request, Response
from pydantic_ai.ui.vercel_ai import VercelAIAdapter

from web_api.agents.agent import DEFAULT_USAGE_LIMITS, AgentDeps, agent
from web_api.deps import AgentModelDep, McpToolsetDep

router = APIRouter(prefix="/chats")


@router.post("", tags=["chats"])
async def main(
    request: Request,
    agent_model: AgentModelDep,
    mcp_toolset: McpToolsetDep,
) -> Response:
    return await VercelAIAdapter.dispatch_request(
        request=request,
        agent=agent,
        model=agent_model,
        deps=AgentDeps(),
        toolsets=[mcp_toolset],
        usage_limits=DEFAULT_USAGE_LIMITS,
        sdk_version=7,
    )
