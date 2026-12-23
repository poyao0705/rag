# ADR-008: Single-Call Decision Model and Deterministic Statutory Store for `classify_ai_risk`

## Context and Problem Statement

`docs/REQUIREMENTS.md` requires a `classify_ai_risk` MCP tool that assesses an AI use case description against the four EU AI Act risk tiers (`prohibited`, `high_risk`, `limited_risk`, `minimal_risk`) and returns the category, supporting citations, and a confidence level. Previously, `services/mcp-server` performed only database retrieval and embedding calls (no LLM inference dependency per ADR-007), while `services/web-api` verified every inline `[cite:<provision_id>]` tag against citations returned by MCP tools (ADR-005).

How should `classify_ai_risk` ground its classification in the ingested EU AI Act corpus, select supporting citations, and produce a meaningful confidence score without introducing unpredictable multi-turn latency or hallucinated citations?

## Considered Options

- **Deterministic in-memory statutory store + single direct `OpenAIDecisionsModel.decide()` call with per-provision narrowing** — Preload the fixed risk-tier provisions (`art_5`, `art_6`, `anx_I`, `anx_III`, `art_50`, `art_95`) from Postgres (`Provision` + `Act`) into RAM in `mcp-server`, send one `/v1/decisions` request containing a 4-way `ChoiceQuestion` (`risk_category`) plus one `NoulQuestion` per mapped `eli_id`, and return the winning tier's narrowed `Citation`s (falling back to all citations mapped to that tier if none reach `0.5`).
- **Deterministic statutory store + single `ChoiceQuestion` with static tier citations** — Same single decision call, but omit per-provision `NoulQuestion`s and always return every provision mapped to the winning tier (e.g. `high_risk` always cites `art_6`, `anx_I`, and `anx_III` together).
- **Dynamic vector/hybrid RAG + generative structured-output LLM (or nested `Agent` loop)** — Retrieve top-k chunks per call and ask a generative LLM or sub-agent inside `mcp-server` to output `{category, confidence, citations}`.
- **Pure rule/keyword classifier inside `mcp-server` (no LLM dependency)** — Classify use cases deterministically without calling an LLM, keeping `pydantic-ai` out of `services/mcp-server`.

## Decision Outcome

Chosen option: **"Deterministic in-memory statutory store + single direct `OpenAIDecisionsModel.decide()` call with per-provision narrowing"**, because it guarantees one bounded API round trip with calibrated decision probabilities, eliminates retrieval misses on fixed risk-tier law, narrows citations to the applicable statutory provisions, and integrates cleanly with `web-api`'s `provision_id` citation verifier.

### Rationale

- **Deterministic grounding over dynamic retrieval:** Risk-tier boundaries in the EU AI Act are defined by a small, fixed set of provisions (`art_5`, `art_6`, `anx_I`, `anx_III`, `art_50`, `art_95`). Loading their full unchunked `Provision` rows from Postgres once at lifespan startup (with lazy reload under `catalog_lock` if the server boots before ingestion, matching ADR-004) guarantees zero retrieval misses and ensures every returned `Citation` carries a persisted `provision_id` valid for ADR-005 verification.
- **Single-call Decision Model over nested `Agent` or generative LLM:** Calling `OpenAIDecisionsModel.decide()` directly sends strictly one `/v1/decisions` request (no multi-turn agent loop) and returns native `ChoiceAnswer.confidence` and `tier_probabilities` rather than self-reported generative floats. Combining the tier `ChoiceQuestion` with per-provision `NoulQuestion`s in the same request narrows `high_risk` citations (e.g. citing `art_6` + `anx_III` without unrelated `anx_I`) at zero extra round trips, while falling back to all mapped tier citations if no `NoulAnswer` meets `DEFAULT_PROVISION_THRESHOLD` (`0.5`).
- **Structured output only:** Decision models do not generate prose; `classify_ai_risk` returns typed `RiskClassification` metadata and lets the outer `web-api` agent synthesize prose (and call `get_provision` if it needs to quote specific clauses). Extending `extract_citations()` in `web-api` to read both `"citation"` and `"citations"` keeps citation verification uniform across all MCP tools.
- **Scoped dependency expansion in `mcp-server`:** Adding `pydantic-ai>=2.78.0` to `services/mcp-server/pyproject.toml` adds no new workspace dependency (already pinned in root `uv.lock` for `web-api`) while keeping Postgres, `Provision` rows, and OpenAI Decisions access encapsulated behind the MCP tool boundary (ADR-004, ADR-007).

### Consequences

- Good, because every `classify_ai_risk` call executes in strictly one `/v1/decisions` HTTP request with bounded timeout/retries and no sub-agent loop risk.
- Good, because returned citations are narrowed within the winning tier, never empty, and guaranteed to exist in Postgres for `verify_citations`.
- Good, because `confidence` and `tier_probabilities` come directly from the Decisions API probability distribution rather than uncalibrated LLM self-estimates.
- Bad, because `services/mcp-server` now depends on `pydantic-ai` and requires an `OPENAI_API_KEY` with access to OpenAI's Decisions API (`gpt-6-luna`), expanding its runtime dependency surface beyond DB + embeddings.
- Bad, because `DEFAULT_PROVISION_THRESHOLD = 0.5` is uncalibrated until measured against a labelled evaluation set, and the static `RISK_TIER_ELI_IDS` map must be updated manually if future EU AI Act amendments introduce new risk-tier articles or annexes.

### Revisit Triggers

Re-evaluate this design if:

- Part E evaluation shows `DEFAULT_PROVISION_THRESHOLD = 0.5` drops relevant citations or admits noisy ones (calibrate per-provision thresholds against the golden dataset).
- EU AI Act amendments or secondary guidance expand risk-tier definitions beyond what fits comfortably in one `/v1/decisions` input context (introduce a pre-filter or hybrid retrieval stage before `decide()`).
- OpenAI's Decisions API is unavailable in a target deployment environment (swap `DecisionClient` to another `pydantic_ai` decision backend or a structured-output LLM with explicit confidence caveats).
