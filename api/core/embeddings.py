from collections.abc import Sequence

import structlog
from openai import AsyncOpenAI

from core.config import settings

logger = structlog.get_logger()

EMBEDDING_DIM = 1536
EMBEDDING_BATCH_SIZE = 100


def create_openai_client() -> AsyncOpenAI:
    return AsyncOpenAI(
        api_key=settings.openai_api_key.get_secret_value(),
        max_retries=3,
        timeout=30.0,
    )


async def embed_texts(
    client: AsyncOpenAI,
    texts: Sequence[str],
    *,
    batch_size: int = EMBEDDING_BATCH_SIZE,
) -> list[list[float]]:
    if not texts:
        return []

    embeddings: list[list[float]] = []
    for start in range(0, len(texts), batch_size):
        batch = list(texts[start : start + batch_size])
        response = await client.embeddings.create(
            model=settings.embedding_model,
            input=batch,
            dimensions=EMBEDDING_DIM,
        )
        ordered = sorted(response.data, key=lambda item: item.index)
        embeddings.extend(item.embedding for item in ordered)
        logger.info(
            "Embedded batch",
            model=settings.embedding_model,
            batch_size=len(batch),
            progress=f"{min(start + batch_size, len(texts))}/{len(texts)}",
        )

    if len(embeddings) != len(texts):
        raise RuntimeError(
            f"Embedding count mismatch: expected {len(texts)}, got {len(embeddings)}"
        )
    return embeddings


async def embed_text(client: AsyncOpenAI, text: str) -> list[float]:
    return (await embed_texts(client, [text]))[0]


class OpenAIQueryEmbedder:
    def __init__(self, client: AsyncOpenAI) -> None:
        self.client = client

    async def embed_query(self, query: str) -> list[float]:
        return await embed_text(self.client, query)
