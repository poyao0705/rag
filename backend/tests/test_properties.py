import asyncio
import string
from collections.abc import Sequence

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.messages import ModelMessage, ModelRequest, ToolReturnPart
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage

from ingest.ingest import _chunk_provision
from rag_core.documents.models import ProvisionBase
from rag_core.documents.retrieval.contracts import (
    RetrievalRequest,
    RetrievedChunk,
)
from rag_core.documents.retrieval.hybrid import HybridRetriever
from rag_core.documents.schemas import Citation, build_eli_id
from web_api.agents.agent import verify_citations


def _make_citation(provision_id: int) -> Citation:
    return Citation(
        provision_id=provision_id,
        document_version="consolidated",
        section_type="article",
        article_number=str(provision_id),
        title=f"Article {provision_id}",
        src_url="https://eur-lex.europa.eu/example",
    )


def _make_chunk(chunk_id: int, score: float) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=chunk_id,
        score=score,
        content=f"Chunk {chunk_id}",
        citation=_make_citation(chunk_id),
    )


class _FixedBranch:
    name: str = "fixed"

    def __init__(self, results: list[RetrievedChunk]) -> None:
        self._results = results

    async def retrieve(self, request: RetrievalRequest) -> Sequence[RetrievedChunk]:
        return self._results[: request.top_k]


def _make_run_context(retrieved_ids: set[int]) -> RunContext[object]:
    messages: list[ModelMessage] = (
        [
            ModelRequest(
                parts=[
                    ToolReturnPart(
                        tool_name="search_ai_act",
                        tool_call_id="call_1",
                        content=[
                            {"citation": _make_citation(pid).model_dump()}
                            for pid in sorted(retrieved_ids)
                        ],
                    )
                ]
            )
        ]
        if retrieved_ids
        else []
    )
    return RunContext(
        deps=None,
        model=TestModel(),
        usage=RunUsage(),
        messages=messages,
    )


@settings(max_examples=50, deadline=None)
@given(
    prefix=st.sampled_from(["", "article ", "Article ", "ARTICLE ", "art_", "ART_"]),
    token=st.text(
        alphabet=string.ascii_letters + string.digits,
        min_size=1,
        max_size=8,
    ),
)
def test_build_eli_id_article_is_canonical_and_idempotent(
    prefix: str, token: str
) -> None:
    first = build_eli_id("article", f"{prefix}{token}")
    assert first.startswith("art_")
    assert first == first.lower()
    assert build_eli_id("article", first) == first


@settings(max_examples=50, deadline=None)
@given(
    prefix=st.sampled_from(["", "annex ", "Annex ", "anx_", "ANX_"]),
    token=st.text(
        alphabet="ivxlcdmIVXLCDM" + string.digits,
        min_size=1,
        max_size=6,
    ),
)
def test_build_eli_id_annex_is_canonical_and_idempotent(
    prefix: str, token: str
) -> None:
    first = build_eli_id("annex", f"{prefix}{token}")
    assert first.startswith("anx_")
    assert first[4:] == first[4:].upper()
    assert build_eli_id("annex", first) == first


@settings(max_examples=50, deadline=None)
@given(
    prefix=st.sampled_from(["", "recital ", "Recital ", "rct_", "RCT_"]),
    leading_zeros=st.sampled_from(["", "0", "00"]),
    recital_num=st.integers(min_value=1, max_value=10_000),
)
def test_build_eli_id_recital_is_canonical_and_idempotent(
    prefix: str, leading_zeros: str, recital_num: int
) -> None:
    first = build_eli_id("recital", f"{prefix}{leading_zeros}{recital_num}")
    assert first == f"rct_{recital_num}"
    assert build_eli_id("recital", first) == first


@settings(max_examples=50, deadline=None)
@given(non_positive=st.integers(max_value=0))
def test_build_eli_id_recital_rejects_non_positive(non_positive: int) -> None:
    with pytest.raises(ValueError, match="Invalid recital number"):
        build_eli_id("recital", non_positive)


@settings(max_examples=50, deadline=None)
@given(
    retrieved=st.sets(st.integers(min_value=1, max_value=500), min_size=1, max_size=10),
    data=st.data(),
)
def test_verify_citations_accepts_any_subset_of_retrieved_ids(
    retrieved: set[int], data: st.DataObject
) -> None:
    chosen = data.draw(st.lists(st.sampled_from(sorted(retrieved)), max_size=6))
    text = " ".join(f"Claim [cite:{pid}]." for pid in chosen)
    ctx = _make_run_context(retrieved)
    assert verify_citations(ctx, text) == text


@settings(max_examples=50, deadline=None)
@given(
    retrieved=st.sets(st.integers(min_value=1, max_value=100), max_size=6),
    missing=st.integers(min_value=101, max_value=500),
)
def test_verify_citations_rejects_unretrieved_id(
    retrieved: set[int], missing: int
) -> None:
    ctx = _make_run_context(retrieved)
    with pytest.raises(ModelRetry):
        verify_citations(ctx, f"Unsupported claim [cite:{missing}].")


@settings(max_examples=50, deadline=None)
@given(
    bad_inner=st.one_of(
        st.just(""),
        st.text(alphabet="abcdefghijklmnopqrstuvwxyz_, ", min_size=1, max_size=12),
        st.from_regex(r" [1-9][0-9]{0,2}|[1-9][0-9]{0,2} ", fullmatch=True),
    )
)
def test_verify_citations_rejects_malformed_tag(bad_inner: str) -> None:
    ctx = _make_run_context({1, 2, 3})
    with pytest.raises(ModelRetry):
        verify_citations(ctx, f"Claim [cite:{bad_inner}].")


@settings(max_examples=50, deadline=None)
@given(
    bm25_ids=st.lists(
        st.integers(min_value=1, max_value=30), min_size=0, max_size=12, unique=True
    ),
    vector_ids=st.lists(
        st.integers(min_value=1, max_value=30), min_size=0, max_size=12, unique=True
    ),
    top_k=st.integers(min_value=1, max_value=15),
    rank_constant=st.integers(min_value=1, max_value=120),
)
def test_hybrid_rrf_invariants(
    bm25_ids: list[int],
    vector_ids: list[int],
    top_k: int,
    rank_constant: int,
) -> None:
    retriever = HybridRetriever(
        bm25=_FixedBranch([_make_chunk(cid, 1.0) for cid in bm25_ids]),
        vector=_FixedBranch([_make_chunk(cid, 1.0) for cid in vector_ids]),
        candidate_top_k=20,
        rank_constant=rank_constant,
    )

    results = asyncio.run(
        retriever.retrieve(RetrievalRequest(query="ai act", top_k=top_k))
    )

    result_ids = [r.chunk_id for r in results]
    union_ids = set(bm25_ids) | set(vector_ids)
    assert len(results) <= top_k
    assert len(result_ids) == len(set(result_ids))
    assert set(result_ids).issubset(union_ids)
    if len(union_ids) <= top_k:
        assert set(result_ids) == union_ids
    assert all(r.score > 0 for r in results)
    for left, right in zip(results, results[1:], strict=False):
        assert left.score >= right.score

    if bm25_ids and vector_ids and bm25_ids[0] == vector_ids[0]:
        assert results[0].chunk_id == bm25_ids[0]


@settings(max_examples=40, deadline=None)
@given(
    body=st.text(
        alphabet=string.ascii_letters + string.digits + " \n.,;:",
        min_size=0,
        max_size=2500,
    ),
    article_num=st.from_regex(r"[1-9][0-9]{0,2}[a-z]?", fullmatch=True),
)
def test_chunk_provision_preserves_indices_and_determinism(
    body: str, article_num: str
) -> None:
    provision = ProvisionBase(
        eli_id=f"art_{article_num}",
        section_type="article",
        article_number=article_num,
        title="Sample Title",
        content=body,
    )
    first = _chunk_provision(provision, "consolidated", "https://example.invalid/act")
    second = _chunk_provision(provision, "consolidated", "https://example.invalid/act")

    assert len(first) >= 1
    assert first == second
    assert [c.chunk_index for c in first] == list(range(len(first)))
    expected_header = f"Article {article_num} — Sample Title"
    assert all(c.content.startswith(expected_header) for c in first)
    assert all(c.document_version == "consolidated" for c in first)
