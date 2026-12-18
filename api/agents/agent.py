from pydantic_ai import Agent, ToolOutput
from pydantic_ai.models.openai import OpenAIResponsesModel
from pydantic_ai.providers.openai import OpenAIProvider

from core.config import settings

model = OpenAIResponsesModel(
    "gpt-6-luna",
    provider=OpenAIProvider(api_key=settings.openai_api_key),
)

agent = Agent(model=model)
