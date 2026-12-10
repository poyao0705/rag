# ADR-001: ParadeDB for Hybrid Retrieval & CRUD

## Context and Problem Statement

The RAG system requires persistent storage for document chunks, structured metadata (such as `document_version`, `section_type`, `article_number`, `annex_number`, and `recital_number`), and vector embeddings. In addition to standard relational CRUD operations, retrieval must support accurate metadata pre-filtering, semantic (vector) search, and lexical (BM25) search to enable hybrid retrieval.

How should we store relational data, full-text indexes, and vector embeddings without introducing unnecessary synchronization complexity or sacrificing transactional consistency?

## Considered Options

- **ParadeDB (PostgreSQL + `pg_search` BM25 + `pgvector`)** — Single Postgres-compatible database providing relational CRUD, BM25 full-text search, and vector similarity search in one engine.
- **PostgreSQL + dedicated Vector Database (e.g., Qdrant, Weaviate, Milvus, Pinecone)** — Relational database as the primary store paired with an external vector/hybrid database synchronized via CDC or dual-writes.
- **PostgreSQL + dedicated Search Engine (e.g., Elasticsearch, OpenSearch)** — Relational database paired with a separate JVM-based search cluster for BM25 and k-NN vector search, synchronized via CDC or dual-writes.
- **Plain PostgreSQL + `pgvector` + native `tsvector`/`ts_rank`** — Single Postgres instance relying on built-in full-text ranking instead of true BM25 scoring.

## Decision Outcome

Chosen option: **"ParadeDB (PostgreSQL + `pg_search` BM25 + `pgvector`)"**, because it provides semantic vector search, BM25 lexical search, and traditional relational CRUD in a single PostgreSQL-compatible data source. This removes the complexity of syncing data to a dedicated vector database or search cluster while preserving transactional consistency and metadata pre-filtering accuracy.

### Rationale

- **Single source of truth:** Relational tables, BM25 indexes, and vector embeddings live in one ACID transactional boundary. Deletes, updates, and metadata changes are immediately consistent across all query paths, maintaining pre-filtering accuracy.
- **Zero sync infrastructure:** Removes the need to build, monitor, and backfill a CDC pipeline (e.g., Debezium) or dual-write logic to an external vector database or search cluster.
- **Native SQL composability:** Hybrid retrieval (combining BM25 and vector scores via Reciprocal Rank Fusion) can be executed alongside relational `JOIN`s and strict metadata filters in standard SQL.
- **Lower operational footprint:** Reduces deployment and maintenance to a single Postgres-compatible instance rather than managing separate relational and JVM/vector clusters.

### Consequences

- Good, because all CRUD, metadata, BM25, and vector data share one ACID transactional boundary with no replication lag or index drift.
- Good, because metadata pre-filtering and hybrid retrieval (BM25 + vector via RRF) execute natively in standard SQL without cross-service orchestration.
- Good, because operational and local development overhead stays minimal with a single database container and zero sync/CDC pipelines to maintain.
- Bad, because heavy search and indexing workloads are coupled with transactional CRUD traffic—both share CPU, RAM, and I/O on the same instance.
- Bad, because it ties the database runtime to the ParadeDB distribution/extensions rather than vanilla PostgreSQL, and offers fewer specialized search features than mature standalone search clusters.

### Revisit Triggers

Re-evaluate splitting search into a dedicated engine if any of the following occur:

- The corpus scales into tens of millions of chunks.
- Concurrent search QPS or indexing workloads measurably degrade transactional CRUD latency.
- Advanced linguistic analysis (custom tokenizers, complex synonyms, faceted aggregations) becomes a hard requirement.
