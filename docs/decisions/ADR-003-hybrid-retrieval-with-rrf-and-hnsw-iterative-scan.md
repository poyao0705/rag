# ADR-003: Composable Hybrid Retrieval with Python RRF and Filtered HNSW Iterative Scan

## Context and Problem Statement

Regulatory queries mix exact legal references (e.g., "Article 50", "biometric categorisation", "Annex III") with conceptual questions (e.g., "AI recruitment screening"). Lexical BM25 and dense vector search each miss cases the other catches, and `pgvector` HNSW indexes can return fewer than `top_k` rows when strict metadata pre-filters are applied. The RAG pipeline also needs to benchmark BM25, vector, and hybrid retrieval independently for evaluation and stay ready for a future reranker stage.

How should we structure the retrieval pipeline, score fusion, and filtered vector search?

## Considered Options

- **Composable `BM25Retriever` + `VectorRetriever` fused in Python via `HybridRetriever` (RRF) with filtered HNSW iterative scan** — Separate `Retriever` implementations returning pure Pydantic DTOs (`RetrievedChunk` + `Citation`), merged by Reciprocal Rank Fusion, with transaction-local `hnsw.iterative_scan` when metadata filters are active.
- **Single-SQL CTE hybrid query** — Execute BM25, vector search, and RRF fusion inside one SQL statement.
- **Vector-only retrieval** — Use `pgvector` cosine similarity alone without BM25 or fusion.
- **Reuse `SQLModel` table classes directly as retrieval/MCP DTOs** — Return ORM models across retrieval, MCP, and agent layers.

## Decision Outcome

Chosen option: **"Composable `BM25Retriever` + `VectorRetriever` fused in Python via `HybridRetriever` (RRF) with filtered HNSW iterative scan"**, because it keeps retrieval strategies independently benchmarkable and extensible (e.g., adding a reranker), prevents filtered HNSW recall loss, and decouples storage models from API/MCP contracts.

### Rationale

- **Hybrid lexical + semantic recall:** BM25 catches exact statutory terms and article references while dense embeddings capture conceptual intent—directly leveraging ParadeDB's combined engine (ADR-001).
- **Scale-invariant rank fusion (RRF):** BM25 scores (unbounded) and cosine similarity (`0–1`) cannot be summed directly; Reciprocal Rank Fusion merges and deduplicates candidate lists cleanly by rank without brittle score calibration.
- **Composable strategies for evaluation & reranking:** Keeping BM25, vector, and hybrid behind a shared `Retriever` protocol enables side-by-side Recall@k / MRR ablations and lets a reranker wrap the same interface later.
- **Filtered HNSW recall:** Enabling transaction-local `hnsw.iterative_scan` (and scaling `hnsw.ef_search`) when metadata filters are active prevents `pgvector` HNSW from under-filling `top_k` under selective `document_version`, `section_type`, or `chapter_number` filters.
- **Storage-independent DTOs:** Pure frozen Pydantic DTOs (`Citation`, `RetrievalRequest`, `RetrievedChunk`) keep SQLAlchemy/SQLModel out of MCP wire contracts and `web-api` (ADR-007).

### Consequences

- Good, because BM25, vector, and hybrid retrieval can be evaluated independently and extended with a reranker without rewriting SQL.
- Good, because metadata-filtered vector queries preserve recall without globally over-tuning Postgres HNSW parameters.
- Bad, because `HybridRetriever` executes BM25 and vector queries sequentially on one `AsyncSession` (two DB round-trips per search instead of one).
- Bad, because explicit mapping is required between ORM `Chunk` rows and retrieval DTOs.

### Revisit Triggers

Re-evaluate this design if:

- Two sequential DB round-trips become a measurable latency bottleneck (switch to concurrent sessions or a single-SQL CTE RRF query).
- Offline evaluation shows RRF alone cannot rank nuanced regulatory passages accurately and a cross-encoder reranker yields a verified Recall/MRR gain.
