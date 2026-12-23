# ADR-002: Provision-Boundary Chunking and Idempotent Multi-Version Ingestion

## Context and Problem Statement

The EU AI Act is published in both original (`32024R1689`) and consolidated (`02024R1689-20260727`) versions, with consolidated texts omitting recitals that remain only in the original version. Regulatory questions require exact citations down to the article, annex, or recital, and re-running ingestion must never duplicate rows or drift out of sync with source documents.

How should we structure the corpus data model, chunking strategy, identifiers, and multi-version updates so retrieval stays accurate, citeable, and idempotent?

## Considered Options

- **Provision-first legislative parsing + bounded sub-chunking + deterministic `eli_id` and `content_hash` idempotency** — Parse EUR-Lex XHTML into a 3-tier `Act -> Provision -> Chunk` hierarchy along legislative boundaries, sub-chunking only long provisions, keyed by `(act_id, eli_id)` and `(provision_id, chunk_index)`.
- **Flat fixed-window chunking over raw document text** — Chunk the entire Act uniformly by token count without preserving article, annex, or recital boundaries.
- **Full drop-and-reload on every ingest run** — Truncate `acts`/`provisions`/`chunks` and re-embed the full corpus each time ingestion runs.

## Decision Outcome

Chosen option: **"Provision-first legislative parsing + bounded sub-chunking + deterministic `eli_id` and `content_hash` idempotency"**, because it preserves legal structure for exact lookup (`get_provision`) and citations while avoiding unnecessary re-embedding on unchanged versions.

### Rationale

- **Legislative fidelity:** Separating unchunked `provisions` (keyed by deterministic ELI identifiers such as `art_50`, `anx_III`, `rct_7`) from retrieval `chunks` lets exact lookup return complete legal text while search operates over bounded, token-sized passages.
- **Idempotency & cost control:** Each `Act` stores a SHA-256 `content_hash` so unchanged sources skip re-embedding. Changed sources upsert provisions and chunks by natural keys and prune removed entries atomically rather than wiping and rebuilding on every run.
- **Denormalized chunk metadata:** Copying structural metadata (`document_version`, `section_type`, `chapter_number`, provision numbers, `title`, `src_url`) onto `Chunk` enables single-table ParadeDB pre-filtering without joins during search.
- **Effective corpus routing:** Default search combines `consolidated` articles and annexes with `original` recitals so recital context is preserved when querying the latest effective law.
- **Embedding dimensions:** Standardizing on `text-embedding-3-small` (`1536` dimensions, coupled to the `PgVector(1536)` column schema) balances retrieval quality, cost, and HNSW index footprint for a single-regulation corpus.

### Consequences

- Good, because re-running ingestion (`jobs/ingest`) is repeatable and skips redundant OpenAI embedding calls.
- Good, because chunk-level retrieval (`search_ai_act`) and full-provision lookup (`get_provision`) remain cleanly linked via `Chunk.provision_id -> Provision.id`.
- Bad, because EUR-Lex XHTML extraction requires maintaining parser heuristics if EUR-Lex markup changes.
- Bad, because `provisions.id` is a database serial key rather than a stable cross-rebuild ID; evaluation fixtures must key on `(document_version, eli_id)` rather than numeric `provision_id`.

### Revisit Triggers

Re-evaluate this design if:

- Additional non-EUR-Lex regulatory sources (PDFs, national guidance) are ingested and require a generalized document parser.
- Retrieval evaluation shows current sub-chunk boundaries frequently split cross-referenced sub-paragraphs needed in a single hit.
- A different embedding model with incompatible vector dimensions is adopted (requires a schema migration and full re-embedding).
