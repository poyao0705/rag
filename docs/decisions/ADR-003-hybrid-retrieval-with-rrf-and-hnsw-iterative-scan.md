# ADR-003: Composable Hybrid Retrieval with Python RRF and Per-Query HNSW Tuning

## Context and Problem Statement

Regulatory queries mix exact legal references (e.g., "Article 50", "biometric categorisation", "Annex III") with conceptual questions (e.g., "AI recruitment screening"). Lexical BM25 and dense vector search each miss cases the other catches, and `pgvector` HNSW indexes can return fewer than `top_k` rows when strict metadata filters are applied. We also need to benchmark BM25, vector, and hybrid retrieval independently for evaluation.

How should we structure the retrieval layer, score fusion, and DTO boundaries?

## Considered Options

- **Composable `BM25Retriever` + `VectorRetriever` fused in Python via `HybridRetriever` (RRF) with pure Pydantic DTOs** — Separate `Retriever` implementations returning `RetrievedChunk` (with nested `Citation`), fused via Reciprocal Rank Fusion (`k=60`, `branch_k = max(top_k * 3, 30)`), and per-query `hnsw.ef_search` / `hnsw.iterative_scan`.
- **Single-SQL CTE hybrid query** — Execute BM25, vector search, and RRF fusion inside one raw SQL statement.
- **Vector-only retrieval** — Use `pgvector` cosine similarity alone without BM25 or fusion.
- **Reuse `SQLModel` (`ChunkBase`) directly as retrieval/MCP DTOs** — Return ORM/table base classes across retrieval, MCP, and agent layers.

## Decision Outcome

Chosen option: **"Composable `BM25Retriever` + `VectorRetriever` fused in Python via `HybridRetriever` (RRF) with pure Pydantic DTOs"**, because it keeps each retrieval strategy independently testable and benchmarkable while solving filtered HNSW recall loss and decoupling storage models from API/MCP contracts.

### Rationale

- **Benchmarkable strategies:** `BM25Retriever`, `VectorRetriever`, and `HybridRetriever` share the same `Retriever` protocol (`api/documents/retrieval/contracts.py`), and `HybridRetriever` accepts injectable `bm25`/`vector` retriever branches, making unit testing and Recall@k / MRR ablations straightforward.
- **Scale-invariant fusion:** BM25 scores (unbounded) and cosine similarity (`0–1`) cannot be summed directly. RRF (`weight / (rank + 60)`) merges by rank and deduplicates by `chunk_id`, while logging per-branch ranks and scores (`_build_candidate_breakdown`) for debugging.
- **Filtered HNSW recall:** `VectorRetriever` sets transaction-local `hnsw.ef_search` (at least `top_k`, capped at `1000`) and enables `hnsw.iterative_scan='strict_order'` whenever metadata filters are active or `top_k > ef_search`, preventing under-filled result sets under selective filters.
- **Clean DTO boundary:** `Citation` (`api/documents/schemas.py`) and `RetrievalRequest`/`RetrievedChunk` (`contracts.py`) are frozen `pydantic.BaseModel` classes with zero SQLAlchemy imports, avoiding coupling MCP schemas to `Chunk` table definitions (`SQLModel`). `Citation` enforces section-identifier invariants at the validation boundary so illegal cross-section or missing-identifier states are unrepresentable.

### Consequences

- Good, because BM25, vector, and hybrid retrievers can be evaluated side by side and later wrapped with a reranker via the same `Retriever` protocol.
- Good, because filtered vector queries maintain recall without tuning global Postgres HNSW settings.
- Bad, because `HybridRetriever` currently runs BM25 and vector queries sequentially on one `AsyncSession` (two DB round-trips per search instead of one).
- Bad, because `chunk_to_retrieved` requires mapping fields explicitly from `Chunk` rows in `bm25.py` and `vector.py`.

### Revisit Triggers

Re-evaluate this design if:

- Two sequential DB round-trips become a measurable latency bottleneck (switch to concurrent queries with separate sessions from `sessionmaker`, or a single-SQL CTE RRF query).
- Evaluation shows RRF alone cannot rank nuanced regulatory passages and a cross-encoder reranker yields a verified Recall/MRR gain.
