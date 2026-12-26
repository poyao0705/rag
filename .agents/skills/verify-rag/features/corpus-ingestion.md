# Idempotent corpus ingestion

Idempotent corpus ingestion fetches the `original` (`32024R1689`) and `consolidated` (`02024R1689-20260727`) EU AI Act XHTML texts from EUR-Lex Cellar, skips re-embedding and database writes when the SHA-256 hash of `EMBEDDING_MODEL`, chunking settings (`450`/`50`), and fetched XHTML matches the stored `acts` row, and maintains consistent `acts`, `provisions`, and `chunks` rows in ParadeDB.

## Sub-features

- `ingest-idempotent-skip` compares the SHA-256 hash of embedding/chunking config plus fetched EUR-Lex XHTML against `acts.content_hash` and skips unchanged versions without re-calling OpenAI embeddings or duplicating rows.
- `ingest-corpus-integrity` preserves both `consolidated` and `original` acts, section breakdowns (`article`, `annex`, `recital`), and non-empty embedded chunks in ParadeDB.

## How to get to it (user POV)

- Run `uv --directory backend run python -m ingest.ingest` from the repository root.

## Driving it with control_rag.py

Preconditions:

- `paradedb-rag` is running on `127.0.0.1:5432` with `uv --directory backend/migrations run alembic upgrade head` applied.
- Outbound HTTPS access to `publications.europa.eu` (EUR-Lex Cellar) is available, and `.env` sets `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`, and `OPENAI_API_KEY` (required at settings load even on skip; set `LOG_LEVEL=INFO` or `DEBUG` so skip/ingest log lines emit).
- Export a `RUN_ID` (for example `export RUN_ID="verify-ingest-$(date +%s)"`); `db-corpus` runs standalone without `launch`/`doctor` and no other verification run should be concurrently mutating ParadeDB.

- **Capture pre-run corpus state.** Record the stored acts, content hashes, and row counts before running ingestion. Run `.agents/skills/verify-rag/scripts/control_rag.py db-corpus --run-id "$RUN_ID" --artifact ingest/before-corpus.json`. Exit code is `0`, `db_ok` and `alembic_at_head` are `true`, and `acts` lists `consolidated` and `original` with their `content_hash` values.
- **Run idempotent ingestion CLI.** Execute the ingestion module and capture its log output and exit status. Run `(set -o pipefail; mkdir -p ~/.cache/rag-verify/artifacts/"$RUN_ID"/ingest && uv --directory backend run python -m ingest.ingest 2>&1 | tee ~/.cache/rag-verify/artifacts/"$RUN_ID"/ingest/ingest-cli.log)`. Command exits `0` and logs `Document unchanged, skipping` for both `original` and `consolidated` (or `Ingested act` if `EMBEDDING_MODEL` changed, the DB held legacy raw-HTML hashes, or the pinned CELEX resource changed—in that case re-run once more to verify `Document unchanged, skipping`).
- **Confirm post-run corpus state (read-only second view).** Re-query ParadeDB after the CLI exits. Run `.agents/skills/verify-rag/scripts/control_rag.py db-corpus --run-id "$RUN_ID" --artifact ingest/after-corpus.json`. Exit code is `0`, `acts` still has exactly two rows (`consolidated` and `original`), `provision_breakdown` retains `consolidated` (`article`, `annex`) and `original` (`article`, `annex`, `recital`), and `chunk_count` equals `embedded_chunk_count` (`655` on the current EUR-Lex snapshots when unchanged) with zero duplicate rows.
- **Proof.** Confirm `before-corpus.json`, `ingest-cli.log`, and `after-corpus.json` all exist under `~/.cache/rag-verify/artifacts/$RUN_ID/ingest/`.

## Gotchas

- `python -m ingest.ingest` accepts no CLI flags (`--version`, `--force`, or `--dry-run` do not exist); it always checks both pinned `SOURCES` (`original` = `32024R1689`, `consolidated` = `02024R1689-20260727`) in order.
- Even on an unchanged re-run, `ingest.ingest` still performs two live HTTP GET requests to `publications.europa.eu` so it can compute each document's config-prefixed SHA-256 hash (`EMBEDDING_MODEL`, chunk size/overlap `450`/`50`, and XHTML); offline networks fail with exit code `1` (`Failed to fetch document`). Changing `EMBEDDING_MODEL` invalidates `acts.content_hash` and triggers full re-embedding.
- On a cold empty database, `ingest.ingest` embeds all chunks (`655` on the current EUR-Lex snapshots) via OpenAI (`EMBEDDING_MODEL`, default `text-embedding-3-small`), which takes ~10-30 seconds and requires valid OpenAI billing/quota.
