from dataclasses import dataclass
from typing import Literal, Protocol, Self

from openai import AsyncOpenAI
from pydantic import BaseModel, ConfigDict, Field, JsonValue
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
from pydantic_ai.models.openai_decisions import OpenAIDecisionsModel
from pydantic_ai.providers.openai import OpenAIProvider
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from rag_core.config import settings
from rag_core.documents.models import Act, Provision
from rag_core.documents.schemas import Citation, parse_section_type

RiskCategory = Literal["prohibited", "high_risk", "limited_risk", "minimal_risk"]

RISK_TIER_ELI_IDS: dict[RiskCategory, tuple[str, ...]] = {
    "prohibited": ("art_5",),
    "high_risk": ("art_6", "anx_I", "anx_III"),
    "limited_risk": ("art_50",),
    "minimal_risk": ("art_95",),
}

RISK_TIER_CRITERIA: dict[str, JsonValue] = {
    "prohibited": (
        "Matches an unacceptable-risk prohibited AI practice under Article 5."
    ),
    "high_risk": (
        "Qualifies as a high-risk AI system under Article 6, Annex I, or Annex III."
    ),
    "limited_risk": (
        "Not prohibited or high-risk, but subject to transparency obligations "
        "under Article 50."
    ),
    "minimal_risk": (
        "Does not fall under prohibited, high-risk, or Article 50 transparency "
        "tiers (voluntary codes under Article 95)."
    ),
}

# shortcut: uncalibrated default 0.5 threshold, tune against labelled golden eval cases once Part E exists
DEFAULT_PROVISION_THRESHOLD = 0.5


def _parse_risk_category(value: str) -> RiskCategory | None:
    if value == "prohibited":
        return "prohibited"
    if value == "high_risk":
        return "high_risk"
    if value == "limited_risk":
        return "limited_risk"
    if value == "minimal_risk":
        return "minimal_risk"
    return None


@dataclass(frozen=True)
class RiskProvision:
    eli_id: str
    risk_category: RiskCategory
    content: str
    citation: Citation


@dataclass(frozen=True)
class RiskReferenceStore:
    version: str | None
    provisions: tuple[RiskProvision, ...]

    @classmethod
    def empty(cls) -> Self:
        return cls(version=None, provisions=())

    @property
    def missing_eli_ids(self) -> tuple[str, ...]:
        present = {prov.eli_id for prov in self.provisions}
        return tuple(
            eli_id
            for eli_ids in RISK_TIER_ELI_IDS.values()
            for eli_id in eli_ids
            if eli_id not in present
        )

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


def create_decision_model(openai_client: AsyncOpenAI) -> OpenAIDecisionsModel:
    return OpenAIDecisionsModel(
        settings.agent_model,
        provider=OpenAIProvider(openai_client=openai_client),
    )


async def load_risk_reference_store(
    session: AsyncSession, version: str | None
) -> RiskReferenceStore:
    if version is None:
        return RiskReferenceStore.empty()

    expected_eli_ids = [
        eli_id for eli_ids in RISK_TIER_ELI_IDS.values() for eli_id in eli_ids
    ]
    rows = (
        await session.execute(
            select(Provision, Act)
            .join(Act, col(Provision.act_id) == col(Act.id))
            .where(
                col(Act.version) == version,
                col(Provision.eli_id).in_(expected_eli_ids),
            )
        )
    ).all()

    by_eli_id: dict[str, tuple[Provision, Act]] = {
        provision.eli_id: (provision, act)
        for provision, act in rows
        if provision.id is not None
    }

    ordered: list[RiskProvision] = []
    for category, eli_ids in RISK_TIER_ELI_IDS.items():
        for eli_id in eli_ids:
            pair = by_eli_id.get(eli_id)
            if pair is None:
                continue
            provision, act = pair
            if provision.id is None:
                continue
            ordered.append(
                RiskProvision(
                    eli_id=provision.eli_id,
                    risk_category=category,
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
            )
    return RiskReferenceStore(version=version, provisions=tuple(ordered))


def _build_decision_request(
    use_case: str, store: RiskReferenceStore
) -> DecisionRequest:
    provisions_by_tier: dict[str, JsonValue] = {
        tier: [
            {
                "eli_id": prov.eli_id,
                "title": prov.citation.title,
                "content": prov.content,
            }
            for prov in store.for_category(tier)
        ]
        for tier in RISK_TIER_ELI_IDS
    }
    state: dict[str, JsonValue] = {
        "use_case": use_case,
        "eu_ai_act_provisions_by_tier": provisions_by_tier,
    }
    questions: dict[str, DecisionQuestion] = {
        "risk_category": ChoiceQuestion(
            instructions=(
                "Classify the AI system in `use_case` into its EU AI Act risk tier "
                "strictly based on `eu_ai_act_provisions_by_tier`."
            ),
            criteria=RISK_TIER_CRITERIA,
        )
    }
    for prov in store.provisions:
        questions[f"provision:{prov.eli_id}"] = NoulQuestion(
            instructions=(
                f"Does EU AI Act provision {prov.eli_id} ({prov.citation.title}) "
                f"in `eu_ai_act_provisions_by_tier.{prov.risk_category}` directly "
                "apply to and support classifying the AI system in `use_case`?"
            )
        )
    return DecisionRequest(state=state, questions=questions)


async def classify_use_case(
    use_case: str,
    store: RiskReferenceStore,
    decision_model: DecisionClient,
    *,
    provision_threshold: float = DEFAULT_PROVISION_THRESHOLD,
) -> RiskClassification:
    cleaned_use_case = use_case.strip()
    if not cleaned_use_case:
        raise ValueError("use_case must be a non-empty description.")
    if not store.is_ready:
        missing = ", ".join(store.missing_eli_ids)
        raise RuntimeError(
            f"Risk classification reference provisions are not loaded; missing: {missing}."
        )

    request = _build_decision_request(cleaned_use_case, store)
    response = await decision_model.decide(request, DecisionModelSettings())

    raw_tier_answer = response.answers.get("risk_category")
    if not isinstance(raw_tier_answer, ChoiceAnswer):
        raise UnexpectedModelBehavior(
            f"Expected ChoiceAnswer for 'risk_category', got {type(raw_tier_answer).__name__}."
        )
    category = _parse_risk_category(raw_tier_answer.choice)
    if category is None:
        raise UnexpectedModelBehavior(
            f"Unsupported risk category {raw_tier_answer.choice!r} from decision model."
        )

    tier_probabilities: dict[RiskCategory, float] = {}
    for label, prob in raw_tier_answer.probabilities.items():
        parsed = _parse_risk_category(label)
        if parsed is None:
            raise UnexpectedModelBehavior(
                f"Unsupported probability label {label!r} from decision model."
            )
        tier_probabilities[parsed] = prob

    tier_provisions = store.for_category(category)
    narrowed = [
        prov.citation
        for prov in tier_provisions
        if isinstance(
            (ans := response.answers.get(f"provision:{prov.eli_id}")), NoulAnswer
        )
        and ans.noul >= provision_threshold
    ]
    citations = narrowed or [prov.citation for prov in tier_provisions]

    return RiskClassification(
        category=category,
        confidence=raw_tier_answer.confidence,
        tier_probabilities=tier_probabilities,
        citations=citations,
    )
