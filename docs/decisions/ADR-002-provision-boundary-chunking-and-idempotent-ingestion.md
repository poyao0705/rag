# ADR-002: Provision-Boundary Chunking and Idempotent Multi-Version Ingestion

## Context and Problem Statement

The EU AI Act is published in both original (`32024R1689`) and consolidated (`02024R1689-20260727`) versions, with consolidated texts omitting recitals that remain only in the original version. Regulatory questions require exact citations down to the article, annex, or recital, and re-running ingestion must never duplicate rows or drift out of sync with source documents.

How should we structure ingestion, chunking, identifiers, and multi-version updates so the corpus stays accurate, citeable, and idempotent?

## Considered Options

- **Provision-first legislative parsing + bounded token splitting (`450` tokens / `50` overlap) + deterministic `eli_id` and `content_hash` idempotency** — Parse EUR-Lex XHTML into `Act -> Provision -> Chunk` along legislative boundaries, only splitting long provisions into sub-chunks, keyed by `(act_id, eli_id)` and `(provision_id, chunk_index)`.
- **Flat fixed-window chunking over raw document text** — Chunk the entire Act uniformly by token count without preserving article/annex/recital boundaries.
- **Full drop-and-reload on every ingest run** — Truncate `acts`/`provisions`/`chunks` and re-embed the full corpus each time ingestion runs.

## Decision Outcome

Chosen option: **"Provision-first legislative parsing + bounded token splitting (`450` tokens / `50` overlap) + deterministic `eli_id` and `content_hash` idempotency"**, because it preserves legal structure for exact lookup (`get_provision`) and citations while avoiding unnecessary re-embedding on unchanged versions.

### Rationale

- **Legislative fidelity:** Storing full unchunked provisions in `provisions` (`art_50`, `anx_III`, `rct_7` via `build_eli_id`) allows `get_provision` to return complete legal text while `chunks` optimizes retrieval granularity (`RecursiveCharacterTextSplitter.from_tiktoken_encoder`, `450` tokens, `50` overlap).
- **Idempotency & cost control:** Each `Act` stores a SHA-256 `content_hash`; unchanged sources are skipped. For changed sources, extraction skips non-positive recital IDs and guards against empty scrapes (raising `RuntimeError` rather than wiping existing rows), then upserts provisions by `(act_id, eli_id)`, upserts chunks by `(provision_id, chunk_index)`, and prunes both stale chunks and stale provisions no longer present in the source (`kept_eli_ids`).
- **Denormalized chunk metadata:** Copying `document_version`, `section_type`, `article_number`, `annex_number`, `recital_number`, `chapter_number`, `title`, and `src_url` onto `Chunk` enables single-table ParadeDB pre-filtering without joins during search.
- **Effective corpus routing:** Default search queries `consolidated` articles/annexes combined with `original` recitals (`include_original_recitals=True`) so recital context is not lost when querying the latest effective law.
- **Embedding model:** `EMBEDDING_MODEL` defaults to `text-embedding-3-small` (`1536` dimensions, coupled to the `PgVector(1536)` schema), balancing retrieval quality, cost, and HNSW index footprint for a single-regulation corpus.

### Consequences

- Good, because re-running `api/scripts/ingest.py` is repeatable and avoids redundant OpenAI embedding calls.
- Good, because `search_ai_act` (chunk-level) and `get_provision` (full provision-level) stay linked through `Chunk.provision_id -> Provision.id`.
- Bad, because EUR-Lex XHTML extraction requires maintaining parser heuristics (`api/scripts/helpers/extraction.py`) if EUR-Lex markup changes.
- Bad, because `provisions.id` is a Postgres serial key rather than a stable cross-rebuild ID; evaluation fixtures must assert on `(document_version, eli_id)` rather than numeric `provision_id`.

### Revisit Triggers

Re-evaluate this design if:

- Additional non-EUR-Lex regulatory sources (PDFs, national guidance) are ingested and require a generalized document parser.
- Evaluation shows `450`/`50` token splits frequently separate cross-referenced sub-paragraphs needed in a single retrieval hit.
