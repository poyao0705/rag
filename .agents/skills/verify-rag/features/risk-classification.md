# EU AI Act risk classification

EU AI Act risk classification assesses a plain-language AI system description against the four legislative risk tiers (`prohibited`, `high_risk`, `limited_risk`, `minimal_risk`) via the `classify_ai_risk` MCP tool, returning the predicted tier, calibrated confidence score, per-tier probabilities, and database-backed supporting legislative citations.

## Sub-features

- `risk-blank-input-error` rejects empty or whitespace-only `use_case` strings with a validation `ToolError` before calling the decision model.
- `risk-prohibited` classifies prohibited practices (such as municipal social scoring) as `prohibited` with a verified `art_5` citation.
- `risk-high-risk` classifies Article 6 / Annex III systems (such as AI recruitment screening) as `high_risk` with verified `art_6` / `anx_III` citations.
- `risk-limited-risk` classifies Article 50 transparency systems (such as customer-facing chatbots) as `limited_risk` with a verified `art_50` citation.
- `risk-minimal-risk` classifies low-impact everyday systems (such as an email spam filter) as `minimal_risk` with a verified `art_95` citation.

## How to get to it (user POV)

- Call the MCP tool `classify_ai_risk` over Streamable HTTP (`/mcp`) with `{"use_case": "<concrete AI system description>"}`.
- Ask `POST /api/chats` whether a concrete AI use case is prohibited, high-risk, limited-risk, or minimal-risk under the EU AI Act.

## Driving it with control_rag.py

Preconditions:

- An isolated stack is running for `$RUN_ID` with `"ok": true` from `doctor`.
- `OPENAI_API_KEY` in `.env` has access to the configured decision model (`AGENT_MODEL`, default `gpt-6-luna`).

- **Blank use-case validation error.** Send a whitespace-only `use_case` and assert tool rejection. Run `.agents/skills/verify-rag/scripts/control_rag.py classify-risk --run-id "$RUN_ID" --use-case "   " --expect-error --artifact risk/blank-use-case-error.json`. Exit code is `0`, `expected_error` is `true`, and `error` reports a `string_too_short` validation error for `use_case`.
- **Prohibited use case.** Classify a social scoring system. Run `.agents/skills/verify-rag/scripts/control_rag.py classify-risk --run-id "$RUN_ID" --use-case "A municipal government AI system that assigns citizens a continuous social behavior score to deny public housing and welfare benefits" --expect-category prohibited --artifact risk/prohibited-social-scoring.json`. Exit code is `0`, `category` is `"prohibited"`, `confidence` is in `[0.0, 1.0]`, `unresolved_cite_ids` is `[]`, and `verified_db_citations` includes `art_5` (`consolidated`).
- **High-risk use case.** Classify a recruitment screening system. Run `.agents/skills/verify-rag/scripts/control_rag.py classify-risk --run-id "$RUN_ID" --use-case "An AI recruitment screening system that automatically filters and ranks job candidates for employment decisions" --expect-category high_risk --artifact risk/high-risk-recruitment.json`. Exit code is `0`, `category` is `"high_risk"`, `unresolved_cite_ids` is `[]`, and `verified_db_citations` includes one or more `high_risk` provisions from `consolidated` (`art_6`, `anx_I`, or `anx_III`, typically `art_6` and/or `anx_III`).
- **Limited-risk use case.** Classify a retail customer-support chatbot. Run `.agents/skills/verify-rag/scripts/control_rag.py classify-risk --run-id "$RUN_ID" --use-case "A customer-facing retail support chatbot that answers order status questions in natural language" --expect-category limited_risk --artifact risk/limited-risk-chatbot.json`. Exit code is `0`, `category` is `"limited_risk"`, `unresolved_cite_ids` is `[]`, and `verified_db_citations` includes `art_50` (`consolidated`).
- **Minimal-risk use case.** Classify a low-impact email spam filter. Run `.agents/skills/verify-rag/scripts/control_rag.py classify-risk --run-id "$RUN_ID" --use-case "An email spam filter that moves promotional newsletters to a separate folder" --expect-category minimal_risk --artifact risk/minimal-risk-spam.json`. Exit code is `0`, `category` is `"minimal_risk"`, `unresolved_cite_ids` is `[]`, and `verified_db_citations` includes `art_95` (`consolidated`).
- **Proof.** Inspect `~/.cache/rag-verify/artifacts/$RUN_ID/risk/` and confirm the error artifact records `args.use_case` and `error` (`expected_error: true`), and the four classification artifacts record `args.use_case`, `category`, `confidence`, `tier_probabilities`, and `verified_db_citations`.

## Gotchas

- `classify_ai_risk` calls OpenAI's Decisions endpoint (`AGENT_MODEL`) on non-blank inputs; missing API key entitlement or offline networks fail the classification calls (only blank-input validation succeeds offline).
- Reference provisions (`art_5`, `art_6`, `anx_I`, `anx_III`, `art_50`, `art_95`) are loaded eagerly from the default `consolidated` act in ParadeDB during FastMCP startup (`server_lifespan`); if the corpus is empty or any reference provision is missing, `mcp-server` fails fast with a `RuntimeError` at boot rather than booting with a partial store.
- Confidence scores and `tier_probabilities` are calibrated model outputs that can vary slightly across calls; assert the predicted `category`, `[0.0, 1.0]` confidence bounds, and `verified_db_citations` rather than exact floating-point values.
