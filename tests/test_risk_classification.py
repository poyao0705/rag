import asyncio
from typing import Any

import pytest
from pydantic_ai.exceptions import UnexpectedModelBehavior
from pydantic_ai.models.decision import (
    ChoiceAnswer,
    DecisionModelSettings,
    DecisionRequest,
    DecisionResponse,
    NoulAnswer,
)

from mcp_server.risk import (
    RISK_TIER_ELI_IDS,
    RiskClassification,
    RiskProvision,
    RiskReferenceStore,
    classify_use_case,
    load_risk_reference_store,
)
from rag_core.documents.models import Act, Provision
from rag_core.documents.schemas import Citation


def _make_store() -> RiskReferenceStore:
    provisions: list[RiskProvision] = []
    pid = 1
    for category, eli_ids in RISK_TIER_ELI_IDS.items():
        for eli_id in eli_ids:
            is_annex = eli_id.startswith("anx_")
            provisions.append(
                RiskProvision(
                    eli_id=eli_id,
                    risk_category=category,
                    content=f"Legislative text for {eli_id}.",
                    citation=Citation(
                        provision_id=pid,
                        document_version="consolidated",
                        section_type="annex" if is_annex else "article",
                        article_number=None
                        if is_annex
                        else eli_id.removeprefix("art_"),
                        annex_number=eli_id.removeprefix("anx_") if is_annex else None,
                        title=f"Title {eli_id}",
                        src_url="https://eur-lex.europa.eu/ai-act",
                    ),
                )
            )
            pid += 1
    return RiskReferenceStore(version="consolidated", provisions=tuple(provisions))


class _FakeDecisionClient:
    def __init__(self, response: DecisionResponse) -> None:
        self.response = response
        self.requests: list[DecisionRequest] = []

    async def decide(
        self, request: DecisionRequest, model_settings: DecisionModelSettings
    ) -> DecisionResponse:
        self.requests.append(request)
        return self.response


def test_classify_use_case_narrows_winning_tier_citations_in_one_call() -> None:
    store = _make_store()
    client = _FakeDecisionClient(
        DecisionResponse(
            model_name="gpt-6-luna",
            answers={
                "risk_category": ChoiceAnswer(
                    choice="high_risk",
                    confidence=0.92,
                    probabilities={
                        "prohibited": 0.02,
                        "high_risk": 0.92,
                        "limited_risk": 0.04,
                        "minimal_risk": 0.02,
                    },
                ),
                "provision:art_5": NoulAnswer(noul=0.05),
                "provision:art_6": NoulAnswer(noul=0.88),
                "provision:anx_I": NoulAnswer(noul=0.12),
                "provision:anx_III": NoulAnswer(noul=0.95),
                "provision:art_50": NoulAnswer(noul=0.10),
                "provision:art_95": NoulAnswer(noul=0.02),
            },
        )
    )

    result = asyncio.run(
        classify_use_case("AI system that ranks job applicants' CVs.", store, client)
    )

    assert isinstance(result, RiskClassification)
    assert len(client.requests) == 1
    assert result.category == "high_risk"
    assert result.confidence == pytest.approx(0.92)
    assert result.tier_probabilities["high_risk"] == pytest.approx(0.92)
    assert [c.eli_id for c in result.citations] == ["art_6", "anx_III"]


def test_classify_use_case_falls_back_to_all_tier_citations_when_none_meet_threshold() -> (
    None
):
    store = _make_store()
    client = _FakeDecisionClient(
        DecisionResponse(
            model_name="gpt-6-luna",
            answers={
                "risk_category": ChoiceAnswer(
                    choice="high_risk",
                    confidence=0.61,
                    probabilities={
                        "prohibited": 0.1,
                        "high_risk": 0.61,
                        "limited_risk": 0.19,
                        "minimal_risk": 0.1,
                    },
                ),
                "provision:art_5": NoulAnswer(noul=0.1),
                "provision:art_6": NoulAnswer(noul=0.3),
                "provision:anx_I": NoulAnswer(noul=0.2),
                "provision:anx_III": NoulAnswer(noul=0.4),
                "provision:art_50": NoulAnswer(noul=0.2),
                "provision:art_95": NoulAnswer(noul=0.1),
            },
        )
    )

    result = asyncio.run(classify_use_case("Borderline scoring tool.", store, client))

    assert result.category == "high_risk"
    assert [c.eli_id for c in result.citations] == ["art_6", "anx_I", "anx_III"]


def test_classify_use_case_rejects_blank_use_case_and_unready_store() -> None:
    store = _make_store()
    client = _FakeDecisionClient(DecisionResponse(model_name="gpt-6-luna", answers={}))

    with pytest.raises(ValueError, match="use_case"):
        asyncio.run(classify_use_case("   ", store, client))

    with pytest.raises(RuntimeError, match="art_5"):
        asyncio.run(classify_use_case("Chatbot", RiskReferenceStore.empty(), client))

    assert client.requests == []


def test_classify_use_case_rejects_unexpected_decision_payload() -> None:
    store = _make_store()
    client = _FakeDecisionClient(
        DecisionResponse(
            model_name="gpt-6-luna",
            answers={"risk_category": NoulAnswer(noul=0.9)},
        )
    )

    with pytest.raises(UnexpectedModelBehavior):
        asyncio.run(classify_use_case("Chatbot", store, client))


def test_load_risk_reference_store_loads_and_orders_provisions() -> None:
    act = Act(
        id=1,
        version="consolidated",
        content_hash="abc",
        src_url="https://eur-lex.europa.eu/ai-act",
        celex_id="02024R1689",
    )
    rows = [
        (
            Provision(
                id=10,
                act_id=1,
                eli_id="art_50",
                section_type="article",
                article_number="50",
                title="Transparency obligations",
                content="Article 50 text",
            ),
            act,
        ),
        (
            Provision(
                id=2,
                act_id=1,
                eli_id="art_5",
                section_type="article",
                article_number="5",
                title="Prohibited AI practices",
                content="Article 5 text",
            ),
            act,
        ),
    ]

    class _FakeSession:
        async def execute(self, stmt: Any) -> Any:
            class _Res:
                def all(self) -> list[Any]:
                    return rows

            return _Res()

    session: Any = _FakeSession()
    empty = asyncio.run(load_risk_reference_store(session, None))
    assert not empty.is_ready

    partial = asyncio.run(load_risk_reference_store(session, "consolidated"))
    assert [p.eli_id for p in partial.provisions] == ["art_5", "art_50"]
    assert not partial.is_ready
    assert partial.missing_eli_ids == ("art_6", "anx_I", "anx_III", "art_95")
