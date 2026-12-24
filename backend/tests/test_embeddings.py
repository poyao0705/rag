import asyncio
from types import SimpleNamespace
from typing import Any, cast

import pytest
from openai import AsyncOpenAI

from rag_core.config import settings
from rag_core.documents.retrieval.contracts import QueryEmbedder
from rag_core.embeddings import (
    EMBEDDING_DIM,
    OpenAIQueryEmbedder,
    create_openai_client,
    embed_text,
    embed_texts,
)


class FakeEmbeddingsEndpoint:
    def __init__(
        self,
        *,
        reverse_order: bool = False,
        drop_last: bool = False,
    ) -> None:
        self.calls: list[dict[str, Any]] = []
        self.reverse_order = reverse_order
        self.drop_last = drop_last

    async def create(
        self,
        *,
        model: str,
        input: list[str],
        dimensions: int,
    ) -> Any:
        call_idx = len(self.calls) + 1
        self.calls.append(
            {"model": model, "input": list(input), "dimensions": dimensions}
        )
        items = [
            SimpleNamespace(
                index=i,
                embedding=[float(call_idx * 100 + i)] + [0.0] * (dimensions - 1),
            )
            for i in range(len(input))
        ]
        if self.drop_last and items:
            items.pop()
        if self.reverse_order:
            items.reverse()
        return SimpleNamespace(data=items)


def _fake_client(endpoint: FakeEmbeddingsEndpoint) -> AsyncOpenAI:
    return cast(AsyncOpenAI, SimpleNamespace(embeddings=endpoint))


def test_create_openai_client_configures_retries_and_timeout() -> None:
    async def _run() -> None:
        async with create_openai_client() as client:
            assert isinstance(client, AsyncOpenAI)
            assert client.max_retries == settings.embedding_max_retries
            assert client.timeout == settings.embedding_timeout

    asyncio.run(_run())


def test_embed_texts_rejects_non_positive_batch_size() -> None:
    endpoint = FakeEmbeddingsEndpoint()
    with pytest.raises(ValueError, match="batch_size must be positive"):
        asyncio.run(embed_texts(_fake_client(endpoint), ["a"], batch_size=0))


def test_embed_texts_empty_input_skips_api() -> None:
    endpoint = FakeEmbeddingsEndpoint()
    result = asyncio.run(embed_texts(_fake_client(endpoint), []))
    assert result == []
    assert endpoint.calls == []


def test_embed_texts_batches_and_preserves_order() -> None:
    endpoint = FakeEmbeddingsEndpoint(reverse_order=True)
    texts = [f"chunk-{i}" for i in range(5)]

    vectors = asyncio.run(embed_texts(_fake_client(endpoint), texts, batch_size=2))

    assert len(vectors) == 5
    assert all(len(v) == EMBEDDING_DIM for v in vectors)
    assert [len(c["input"]) for c in endpoint.calls] == [2, 2, 1]
    assert all(c["model"] == settings.embedding_model for c in endpoint.calls)
    assert all(c["dimensions"] == EMBEDDING_DIM for c in endpoint.calls)
    assert [v[0] for v in vectors] == [100.0, 101.0, 200.0, 201.0, 300.0]


def test_embed_texts_raises_on_count_mismatch() -> None:
    endpoint = FakeEmbeddingsEndpoint(drop_last=True)

    with pytest.raises(RuntimeError, match="Embedding count mismatch"):
        asyncio.run(embed_texts(_fake_client(endpoint), ["a", "b"], batch_size=2))


def test_embed_text_single_query_helper() -> None:
    endpoint = FakeEmbeddingsEndpoint()
    vec = asyncio.run(embed_text(_fake_client(endpoint), "prohibited AI practices"))

    assert len(vec) == EMBEDDING_DIM
    assert len(endpoint.calls) == 1
    assert endpoint.calls[0]["input"] == ["prohibited AI practices"]


def test_openai_query_embedder_implements_protocol() -> None:
    endpoint = FakeEmbeddingsEndpoint()
    embedder: QueryEmbedder = OpenAIQueryEmbedder(_fake_client(endpoint))
    vec = asyncio.run(embedder.embed_query("prohibited AI practices"))

    assert len(vec) == EMBEDDING_DIM
    assert len(endpoint.calls) == 1
    assert endpoint.calls[0]["input"] == ["prohibited AI practices"]


@pytest.mark.skip(
    reason="Requires live OpenAI API call to verify real embedding model output"
)
def test_live_openai_embedding_model_returns_expected_dimensions() -> None:
    async def _run() -> list[float]:
        async with create_openai_client() as client:
            return await embed_text(client, "EU AI Act Article 5 prohibited practices")

    vec = asyncio.run(_run())
    assert len(vec) == EMBEDDING_DIM
