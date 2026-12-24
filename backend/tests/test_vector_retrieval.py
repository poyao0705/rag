import asyncio
from typing import Any, cast

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from rag_core.documents.retrieval.contracts import RetrievalFilters, RetrievalRequest
from rag_core.documents.retrieval.vector import (
    DEFAULT_HNSW_EF_SEARCH,
    MAX_HNSW_EF_SEARCH,
    VectorRetriever,
)


class FakeEmbedder:
    async def embed_query(self, query: str) -> list[float]:
        return [0.1, 0.2, 0.3]


class FakeResult:
    def all(self) -> list[Any]:
        return []


class RecordingSession:
    def __init__(self) -> None:
        self.executed: list[tuple[Any, dict[str, Any] | None]] = []

    async def execute(
        self,
        statement: Any,
        params: dict[str, Any] | None = None,
    ) -> FakeResult:
        self.executed.append((statement, params))
        return FakeResult()


def _make_retriever(
    *, ef_search: int = DEFAULT_HNSW_EF_SEARCH
) -> tuple[VectorRetriever, RecordingSession]:
    session = RecordingSession()
    retriever = VectorRetriever(
        cast(AsyncSession, session),
        FakeEmbedder(),
        ef_search=ef_search,
    )
    return retriever, session


def test_vector_retriever_defaults_ef_search_and_disables_iterative_scan_unfiltered() -> (
    None
):
    retriever, session = _make_retriever()

    asyncio.run(retriever.retrieve(RetrievalRequest(query="high risk ai", top_k=10)))

    assert len(session.executed) == 2
    config_stmt, config_params = session.executed[0]
    assert "set_config('hnsw.ef_search'" in str(config_stmt)
    assert "set_config('hnsw.iterative_scan'" in str(config_stmt)
    assert config_params == {"ef_search": "40", "iterative_scan": "off"}


def test_vector_retriever_raises_ef_search_for_large_top_k() -> None:
    retriever, session = _make_retriever()

    asyncio.run(retriever.retrieve(RetrievalRequest(query="high risk ai", top_k=80)))

    _, config_params = session.executed[0]
    assert config_params == {"ef_search": "80", "iterative_scan": "off"}


def test_vector_retriever_enables_iterative_scan_when_filters_present() -> None:
    retriever, session = _make_retriever()
    request = RetrievalRequest(
        query="high risk ai",
        top_k=5,
        filters=RetrievalFilters(section_type="annex"),
    )

    asyncio.run(retriever.retrieve(request))

    _, config_params = session.executed[0]
    assert config_params == {"ef_search": "40", "iterative_scan": "strict_order"}


def test_vector_retriever_clamps_ef_search_and_enables_iterative_scan_above_max() -> (
    None
):
    retriever, session = _make_retriever()

    asyncio.run(
        retriever.retrieve(
            RetrievalRequest(query="high risk ai", top_k=MAX_HNSW_EF_SEARCH + 200)
        )
    )

    _, config_params = session.executed[0]
    assert config_params == {
        "ef_search": str(MAX_HNSW_EF_SEARCH),
        "iterative_scan": "strict_order",
    }


def test_vector_retriever_respects_custom_ef_search_floor_and_validates_bounds() -> (
    None
):
    retriever, session = _make_retriever(ef_search=100)

    asyncio.run(retriever.retrieve(RetrievalRequest(query="high risk ai", top_k=10)))

    _, config_params = session.executed[0]
    assert config_params == {"ef_search": "100", "iterative_scan": "off"}

    with pytest.raises(ValueError, match="ef_search"):
        _make_retriever(ef_search=0)

    with pytest.raises(ValueError, match="ef_search"):
        _make_retriever(ef_search=MAX_HNSW_EF_SEARCH + 1)
