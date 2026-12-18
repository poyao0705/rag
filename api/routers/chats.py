from fastapi import APIRouter, Request
from pydantic_ai.ui.vercel_ai import VercelAIAdapter

from agents.agent import agent

router = APIRouter(prefix="/chats")


@router.post("", tags=["chats"])
async def main(request: Request):
    return await VercelAIAdapter.dispatch_request(
        request=request, agent=agent, sdk_version=7
    )
    # return {"message": "Hello, World!"}
