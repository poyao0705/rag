# Exact provision lookup

Exact provision lookup lets an MCP client, the chat assistant, or an HTTP client (such as the frontend citation drawer) fetch the complete, unchunked legislative text and citation metadata of any specific EU AI Act article, annex, or recital by identifier or database `provision_id`.

## Sub-features

- `provision-article-normalized` resolves human-written article identifiers (such as `"5"`, `"Article 5"`, or `"art_5"`) to canonical `art_<n>` provisions in `consolidated` by default.
- `provision-annex-normalized` resolves case-insensitive annex identifiers (such as `"iii"` or `"Annex III"`) to canonical `anx_<ROMAN>` provisions.
- `provision-recital-autoroute` automatically fetches recitals from `original` when `document_version` is omitted.
- `provision-cross-version-hint` returns an error naming `['original']` when a recital is requested explicitly from `consolidated`.
- `provision-invalid-id` rejects non-existent numbers or non-positive recital numbers with a clear error message.
- `provision-http-ok` serves `GET /api/provisions/{provision_id}` with HTTP `200` and the full `ProvisionDocument` JSON for a persisted `provision_id`.
- `provision-http-not-found` returns HTTP `404` when `provision_id` does not exist in ParadeDB.
- `provision-http-invalid-id` returns HTTP `422` when `provision_id` is non-positive (`<= 0`) or exceeds Postgres 32-bit `INTEGER` max (`2147483647`).

## How to get to it (user POV)

- Connect an MCP Streamable HTTP client to `/mcp` and call `get_provision(section_type, number, document_version=None)`.
- Send `GET /api/provisions/{provision_id}` to FastAPI (used directly by the frontend `/chat` citation drawer via `/api/provisions/$provisionId` when clicking an inline `[cite:<provision_id>]` chip).
- Ask about a specific article, annex, or recital by number through `POST /api/chats`, which calls `get_provision`.

## Driving it with control_rag.py

Preconditions:

- An isolated stack is running for `$RUN_ID` with `"ok": true` from `doctor`.
- ParadeDB holds both `consolidated` and `original` versions of the EU AI Act.

- **Normalized article lookup.** Fetch Article 5 using a human-prefixed label. Run `.agents/skills/verify-rag/scripts/control_rag.py provision --run-id "$RUN_ID" --section-type article --number "Article 5" --artifact provision/article-5.json`. Exit code is `0`, `eli_id` is `"art_5"`, `citation.document_version` is `"consolidated"`, `citation.article_number` is `"5"`, and `content_length` exceeds `1000`.
- **Case-insensitive annex lookup.** Fetch Annex III using lowercase input. Run `.agents/skills/verify-rag/scripts/control_rag.py provision --run-id "$RUN_ID" --section-type annex --number "annex iii" --artifact provision/annex-iii.json`. Exit code is `0`, `eli_id` is `"anx_III"`, `citation.document_version` is `"consolidated"`, and `citation.annex_number` is `"III"`.
- **Automatic recital routing.** Fetch Recital 7 without specifying `document_version`. Run `.agents/skills/verify-rag/scripts/control_rag.py provision --run-id "$RUN_ID" --section-type recital --number "Recital 7" --artifact provision/recital-7.json`. Exit code is `0`, `eli_id` is `"rct_7"`, `citation.document_version` is `"original"`, and `citation.recital_number` is `7`.
- **Explicit original article lookup.** Fetch Article 5 from `original` to compare versions. Run `.agents/skills/verify-rag/scripts/control_rag.py provision --run-id "$RUN_ID" --section-type article --number "5" --document-version original --artifact provision/article-5-original.json`. Exit code is `0`, `eli_id` is `"art_5"`, and `citation.document_version` is `"original"`.
- **Cross-version recital error hint.** Request Recital 7 explicitly from `consolidated`. Run `.agents/skills/verify-rag/scripts/control_rag.py provision --run-id "$RUN_ID" --section-type recital --number "7" --document-version consolidated --expect-error --artifact provision/recital-consolidated-error.json`. Exit code is `0` (`expected_error: true`) and `error` contains `Provision 'rct_7' was not found in document_version 'consolidated', but exists in: ['original'].`.
- **Unknown and malformed identifiers.** Request non-existent Article `999` and invalid Recital `0`. Run `.agents/skills/verify-rag/scripts/control_rag.py provision --run-id "$RUN_ID" --section-type article --number "999" --expect-error --artifact provision/article-999-error.json` and `.agents/skills/verify-rag/scripts/control_rag.py provision --run-id "$RUN_ID" --section-type recital --number "0" --expect-error --artifact provision/recital-0-error.json`. Both commands exit `0` (`expected_error: true`) with descriptive `ToolError` messages.
- **HTTP lookup by database `provision_id`.** Take `citation.provision_id` from `provision/article-5.json` (for example `312`) and run `.agents/skills/verify-rag/scripts/control_rag.py provision-http --run-id "$RUN_ID" --provision-id 312 --expect-status 200 --artifact provision/http-article-5.json`. Exit code is `0`, `status_code` is `200`, `eli_id` is `"art_5"`, `citation.provision_id` is `312`, and `content_length` exceeds `1000`.
- **HTTP missing and out-of-range IDs.** Run `.agents/skills/verify-rag/scripts/control_rag.py provision-http --run-id "$RUN_ID" --provision-id 999999 --expect-status 404 --artifact provision/http-not-found.json`, `.agents/skills/verify-rag/scripts/control_rag.py provision-http --run-id "$RUN_ID" --provision-id 0 --expect-status 422 --artifact provision/http-zero-error.json`, and `.agents/skills/verify-rag/scripts/control_rag.py provision-http --run-id "$RUN_ID" --provision-id 2147483648 --expect-status 422 --artifact provision/http-overflow-error.json`. All three exit `0` matching their expected HTTP status codes.
- **Proof.** Confirm all eleven artifacts exist under `~/.cache/rag-verify/artifacts/$RUN_ID/provision/` with full `ProvisionDocument` payloads, exact `ToolError` strings, and HTTP `200`/`404`/`422` results.

## Gotchas

- `get_provision` does not call OpenAI embeddings, so it succeeds offline as long as ParadeDB is populated.
- Annex identifiers use Roman numerals (`I`, `III`, `XIII`), not Arabic digits (`3` resolves to `anx_3`, which does not exist in the EU AI Act).
- Consolidated amendments can introduce alphanumeric article identifiers (such as `75a`); pass alphanumeric suffixes verbatim without spaces.
