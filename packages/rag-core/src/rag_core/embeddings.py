from collections.abc import Sequence

import structlog
from openai import AsyncOpenAI

from rag_core.config import settings

logger = structlog.get_logger()

EMBEDDING_DIM = 1536


def create_openai_client() -> AsyncOpenAI:
    return AsyncOpenAI(
        api_key=settings.openai_api_key.get_secret_value(),
        max_retries=settings.embedding_max_retries,
        timeout=settings.embedding_timeout,
    )


async def embed_texts(
    client: AsyncOpenAI,
    texts: Sequence[str],
    *,
    batch_size: int | None = None,
) -> list[list[float]]:
    resolved_batch_size = (
        settings.embedding_batch_size if batch_size is None else batch_size
    )
    if resolved_batch_size <= 0:
        raise ValueError("batch_size must be positive")
    if not texts:
        return []

    embeddings: list[list[float]] = []
    for start in range(0, len(texts), resolved_batch_size):
        batch = list(texts[start : start + resolved_batch_size])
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
            progress=f"{min(start + resolved_batch_size, len(texts))}/{len(texts)}",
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
