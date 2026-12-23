from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from fastmcp.exceptions import ToolError
from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError
from pydantic_ai.exceptions import UnexpectedModelBehavior
from pydantic_ai.models.decision import (
    ChoiceAnswer,
    ChoiceQuestion,
    DecisionModelSettings,
    DecisionQuestion,
    DecisionRequest,
    DecisionResponse,
    NoulAnswer,
    NoulQuestion,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from rag_core.documents.models import Act, Provision
from rag_core.documents.schemas import Citation, parse_section_type


class RiskCategory(StrEnum):
    PROHIBITED = "prohibited"
    HIGH_RISK = "high_risk"
    LIMITED_RISK = "limited_risk"
    MINIMAL_RISK = "minimal_risk"


RISK_TIER_ELI_IDS: dict[RiskCategory, tuple[str, ...]] = {
    RiskCategory.PROHIBITED: ("art_5",),
    RiskCategory.HIGH_RISK: ("art_6", "anx_I", "anx_III"),
    RiskCategory.LIMITED_RISK: ("art_50",),
    RiskCategory.MINIMAL_RISK: ("art_95",),
}

ELI_TO_RISK_CATEGORY: dict[str, RiskCategory] = {
    eli_id: category
    for category, eli_ids in RISK_TIER_ELI_IDS.items()
    for eli_id in eli_ids
}

RISK_TIER_CRITERIA: dict[str, JsonValue] = {
    RiskCategory.PROHIBITED: (
        "Matches an unacceptable-risk prohibited AI practice under Article 5."
    ),
    RiskCategory.HIGH_RISK: (
        "Qualifies as a high-risk AI system under Article 6, Annex I, or Annex III."
    ),
    RiskCategory.LIMITED_RISK: (
        "Not prohibited or high-risk, but subject to transparency obligations "
        "under Article 50."
    ),
    RiskCategory.MINIMAL_RISK: (
        "Does not fall under prohibited, high-risk, or Article 50 transparency "
        "tiers (voluntary codes under Article 95)."
    ),
}

# shortcut: uncalibrated default 0.5 threshold, tune against labelled golden eval cases once Part E exists
DEFAULT_PROVISION_THRESHOLD = 0.5


@dataclass(frozen=True)
class RiskProvision:
    eli_id: str
    risk_category: RiskCategory
    content: str
    citation: Citation


@dataclass(frozen=True)
class RiskReferenceStore:
    version: str | None = None
    provisions: tuple[RiskProvision, ...] = ()

    @property
    def missing_eli_ids(self) -> tuple[str, ...]:
        present = {prov.eli_id for prov in self.provisions}
        return tuple(eli_id for eli_id in ELI_TO_RISK_CATEGORY if eli_id not in present)

    @property
    def is_ready(self) -> bool:
        return not self.missing_eli_ids

    def for_category(self, category: RiskCategory) -> tuple[RiskProvision, ...]:
        return tuple(prov for prov in self.provisions if prov.risk_category == category)


class RiskClassification(BaseModel):
    model_config = ConfigDict(frozen=True)

    category: RiskCategory
    confidence: float = Field(ge=0.0, le=1.0)
    tier_probabilities: dict[RiskCategory, float]
    citations: list[Citation]


class DecisionClient(Protocol):
    async def decide(
        self, request: DecisionRequest, model_settings: DecisionModelSettings
    ) -> DecisionResponse: ...


async def load_risk_reference_store(
    session: AsyncSession, version: str | None
) -> RiskReferenceStore:
    if version is None:
        return RiskReferenceStore()

    rows = (
        await session.execute(
            select(Provision, Act)
            .join(Act, col(Provision.act_id) == col(Act.id))
            .where(
                col(Act.version) == version,
                col(Provision.eli_id).in_(list(ELI_TO_RISK_CATEGORY)),
            )
        )
    ).all()

    by_eli_id: dict[str, RiskProvision] = {
        provision.eli_id: RiskProvision(
            eli_id=provision.eli_id,
            risk_category=ELI_TO_RISK_CATEGORY[provision.eli_id],
            content=provision.content,
            citation=Citation(
                provision_id=provision.id,
                document_version=act.version,
                section_type=parse_section_type(provision.section_type),
                article_number=provision.article_number,
                annex_number=provision.annex_number,
                recital_number=provision.recital_number,
                chapter_number=provision.chapter_number,
                title=provision.title,
                src_url=act.src_url,
            ),
        )
        for provision, act in rows
        if provision.id is not None and provision.eli_id in ELI_TO_RISK_CATEGORY
    }
    ordered = tuple(
        by_eli_id[eli_id] for eli_id in ELI_TO_RISK_CATEGORY if eli_id in by_eli_id
    )
    return RiskReferenceStore(version=version, provisions=ordered)


async def classify_use_case(
    use_case: str,
    store: RiskReferenceStore,
    decision_model: DecisionClient,
    *,
    provision_threshold: float = DEFAULT_PROVISION_THRESHOLD,
) -> RiskClassification:
    if not store.is_ready:
        missing = ", ".join(store.missing_eli_ids)
        raise ToolError(
            f"Risk classification reference provisions are not loaded; missing: {missing}."
        )

    state: dict[str, JsonValue] = {
        "use_case": use_case,
        "eu_ai_act_provisions_by_tier": {
            tier: [
                {
                    "eli_id": prov.eli_id,
                    "title": prov.citation.title,
                    "content": prov.content,
                }
                for prov in store.for_category(tier)
            ]
            for tier in RISK_TIER_ELI_IDS
        },
    }
    questions: dict[str, DecisionQuestion] = {
        "risk_category": ChoiceQuestion(
            instructions=(
                "Classify the AI system in `use_case` into its EU AI Act risk tier "
                "strictly based on `eu_ai_act_provisions_by_tier`."
            ),
            criteria=RISK_TIER_CRITERIA,
        ),
        **{
            f"provision:{prov.eli_id}": NoulQuestion(
                instructions=(
                    f"Does EU AI Act provision {prov.eli_id} ({prov.citation.title}) "
                    f"in `eu_ai_act_provisions_by_tier.{prov.risk_category}` directly "
                    "apply to and support classifying the AI system in `use_case`?"
                )
            )
            for prov in store.provisions
        },
    }

    response = await decision_model.decide(
        DecisionRequest(state=state, questions=questions),
        DecisionModelSettings(),
    )

    tier_answer = response.answers.get("risk_category")
    if not isinstance(tier_answer, ChoiceAnswer):
        raise UnexpectedModelBehavior(
            f"Expected ChoiceAnswer for 'risk_category', got {type(tier_answer).__name__}."
        )

    try:
        category = RiskCategory(tier_answer.choice)
        tier_provisions = store.for_category(category)
        narrowed = [
            prov.citation
            for prov in tier_provisions
            if isinstance(
                (ans := response.answers.get(f"provision:{prov.eli_id}")), NoulAnswer
            )
            and ans.noul >= provision_threshold
        ]
        return RiskClassification.model_validate(
            {
                "category": category,
                "confidence": tier_answer.confidence,
                "tier_probabilities": tier_answer.probabilities,
                "citations": narrowed or [prov.citation for prov in tier_provisions],
            }
        )
    except (ValueError, ValidationError) as exc:
        raise UnexpectedModelBehavior(f"Invalid decision payload: {exc}") from exc
