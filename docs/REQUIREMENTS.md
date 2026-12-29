# Project Requirements: Regulatory RAG & Agent System (EU AI Act)

## 1. Overview

Build an end-to-end Retrieval-Augmented Generation (RAG) and agentic system over the EU AI Act. The system must answer regulatory questions with verifiable citations, refuse unsupported queries, expose domain tools through a custom Model Context Protocol (MCP) server, and prove its retrieval and generation quality through a repeatable evaluation suite.

### Implementation Modes

- **Full Spec (10 to 12 hours):** Complete Parts A through E, including all mandatory MCP tools, at least two optional MCP tools, multi-turn agent orchestration, and the evaluation report.
- **Timed FDE Core (5 hours):** Complete Parts A, B, and E in full. Scope Parts C and D down to two MCP tools (hybrid or semantic search plus exact article lookup) with structured latency logging and explicit failure handling.

### Engineering & Defence Expectations

AI coding tools and open-source frameworks are permitted. Every architectural choice, default parameter, prompt template, and retrieval trade-off must be documented and defendable during a live technical review.

---

## 2. Functional Requirements

### Part A: Data Ingestion and Indexing

- [x] **Multi-version ingestion:** Write a repeatable script that downloads or loads both the original and consolidated versions of the EU AI Act.
- [x] **Persistent vector storage:** Generate embeddings and store document chunks with structured metadata in a persistent database.
- [x] **Idempotency:** Re-running the ingestion pipeline must not create duplicate records (use deterministic IDs or upsert logic keyed by document version and provision).
- [x] **Chunking strategy:** Split documents along legislative boundaries (articles, paragraphs, recitals, annexes) rather than arbitrary fixed token windows where possible. Document the chunking design, overlap policy, and embedding model choice in `README.md`.
- [x] **Structured metadata:** Persist metadata fields on every chunk to support filtered retrieval (at minimum: `document_version`, `section_type`, `article_number`, `annex_number`, `recital_number`, `title`, and source URL or path).

### Part B: RAG Pipeline

- [x] **Retrieval and synthesis:** Build a query pipeline that retrieves relevant passages and synthesises grounded answers strictly from retrieved context.
- [x] **Precise citations:** Every factual claim must cite the exact article, paragraph, recital, or annex, along with the document version (original vs. consolidated).
- [x] **Citation verification:** Verify that every cited provision in the final response actually exists in the retrieved context returned for that query.
- [x] **Controlled refusal:** Refuse to answer or flag insufficient evidence when the retrieved context does not support a question. Do not fall back to ungrounded model knowledge.
- [x] **Metadata filtering:** Support filtering queries by metadata attributes (such as document version, section type, or specific chapter/annex).
- [ ] **Optional retrieval upgrades (measured):** Implement hybrid search (keyword + vector), reranking, or query rewriting only if you benchmark them against your baseline and report the delta.

### Part C: Custom MCP Server

Build a local MCP server exposing tools with strictly typed input schemas and structured outputs.

#### Mandatory Tools (all 3 required for Full Spec)

- [x] **`search_ai_act`:** Semantic or hybrid search across the EU AI Act with optional metadata filters, returning ranked passages, scores, and citation metadata.
- [x] **`get_provision`:** Exact lookup of a specific article, recital, or annex (optionally filtered by document version).
- [ ] **`classify_ai_risk`:** Assess an AI use case description against the EU AI Act risk tiers (prohibited, high-risk, limited risk, minimal risk), returning the category, supporting citations, and a confidence level.

#### Additional Tools (implement at least 2 for Full Spec)

- [ ] **`get_obligations`:** Retrieve regulatory obligations filtered by actor role (e.g., provider, deployer, importer, distributor) and risk category.
- [ ] **`diff_provisions`:** Compare and highlight changes for a given article or annex between the original and consolidated versions of the EU AI Act.
- [ ] **`extract_timelines`:** Extract compliance deadlines and implementation dates dynamically from the legislative text rather than hardcoding dates.
- [ ] **`search_arxiv` (bonus):** Search related academic papers via the arXiv API to supplement regulatory context.

### Part D: Agent Orchestration

- [x] **Dynamic tool discovery:** Connect an agent to the custom MCP server via an MCP client so available tools and schemas are discovered dynamically at runtime.
- [x] **Autonomous multi-step execution:** Allow the agent to select, invoke, and chain multiple tools to answer compound questions.
- [x] **Conversational state:** Maintain multi-turn context across follow-up questions with clear context-window management.
- [x] **Loop and error safeguards:** Enforce a maximum tool-call iteration cap, handle malformed arguments or tool exceptions gracefully without crashing, and return actionable error messages to the model.
- [x] **Execution tracing:** Log every tool invocation with its tool name, input arguments, structured output summary, status, and latency in milliseconds. Ensure secrets and sensitive data are not written to traces.

### Part E: Interface and Evaluation

- [x] **User interface:** Provide a CLI or lightweight web UI to run interactive queries and inspect citations and tool traces.
- [ ] **Golden evaluation dataset:** Create a version-controlled dataset containing:
  - At least 15 answerable regulatory questions paired with expected source articles, recitals, or annexes.
  - At least 3 out-of-scope or unanswerable questions designed to test refusal behaviour.
- [ ] **Automated evaluation harness:** Write a reproducible script that runs the golden dataset against the pipeline and computes retrieval metrics (e.g., Recall@k, MRR, citation hit rate) and refusal accuracy.
- [ ] **Evaluation report:** Document scores, concrete failure cases (at least 2 to 3 specific queries that failed or scored poorly), root-cause analysis (retrieval miss vs. ranking vs. synthesis), and concrete next steps.

---

## 3. Non-Functional Requirements

- **Observability and debuggability:** It must be possible to inspect the exact retrieved chunks, similarity scores, and final prompt payload sent to the LLM for any single query.
- **Operational reliability:** Handle upstream LLM and embedding API rate limits and transient errors with bounded retries and clear error states.
- **Configuration hygiene:** Manage API keys and runtime configuration through environment variables (`.env.example` included; no hardcoded secrets).
- **Reproducibility:** Pin all dependencies so a reviewer can clone the repository, run ingestion, start the app, and execute the evaluation script cleanly.

---

## 4. Reference Test Queries

The system must handle at least the following query patterns accurately:

1. "Which AI practices are prohibited under the AI Act?"
2. "Would an AI-powered recruitment screening system be classified as high-risk?"
3. "What transparency obligations apply to customer-facing chatbots?"
4. "Have specific regulatory provisions changed between the original and consolidated versions?"

---

## 5. Expected Deliverables

- [ ] **Source repository** with clean, incremental commit history.
- [ ] **`README.md`** covering local setup, environment variables, ingestion steps, evaluation commands, and key architectural trade-offs (including what breaks at 100x document scale).
- [ ] **System architecture diagram** showing ingestion, storage, retrieval, MCP server, agent loop, and UI boundaries.
- [ ] **Evaluation report** (`EVAL_REPORT.md` or README section) with baseline metrics, optional upgrade comparisons, failure cases, and planned improvements.
- [ ] **Demo readiness:** Able to walk through a 5-minute client-style demo covering a cited query, a refusal case, a version diff or exact lookup, and live debugging of a retrieval trace.
- [ ] **Containerisation (bonus):** `Dockerfile` and `docker-compose.yml` for one-command local startup.
