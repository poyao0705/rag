# EU AI Act hybrid search

EU AI Act hybrid search lets an MCP client or the chat assistant retrieve ranked passages across articles, annexes, and recitals using combined keyword and semantic search, optionally narrowed by document version, section type, or chapter.

## Sub-features

- `search-schema-catalog` exposes dynamically populated `document_version` and `chapter_number` enums plus a chapter table of contents on the `search_ai_act` tool schema.
- `search-effective-default` searches `consolidated` articles and annexes together with `original` recitals when `document_version` is omitted.
- `search-filtered` narrows results by `section_type`, `chapter_number`, or explicit `document_version`.
- `search-invalid-filter` rejects an unknown `chapter_number` or `document_version` with an actionable error listing valid values.
- `search-blank-query` rejects empty or whitespace-only `query` strings (`minLength: 1`) with a `string_too_short` validation `ToolError` before calling OpenAI.

## How to get to it (user POV)

- Connect an MCP Streamable HTTP client to `/mcp` and call `search_ai_act(query, document_version=None, section_type=None, chapter_number=None)`.
- Ask an open-ended regulatory question through `POST /api/chats`, which invokes `search_ai_act` as a tool.

## Driving it with control_rag.py

Preconditions:

- An isolated stack is running for `$RUN_ID` with `"ok": true` from `doctor`.
- `OPENAI_API_KEY` in `.env` is valid for query embedding generation.
- ParadeDB holds both `consolidated` and `original` versions of the EU AI Act.

- **Inspect dynamic tool catalog.** List FastMCP tools and schemas. Run `.agents/skills/verify-rag/scripts/control_rag.py mcp-tools --run-id "$RUN_ID" --artifact search/mcp-tools.json`. Exit code is `0`, `tools` includes `search_ai_act`, its description lists `Available document_version values: consolidated, original` and `Available chapters:` (`I` through `XIII`), and its `inputSchema` sets `minLength: 1` on `query` plus `enum` inside the `anyOf` string branches of `document_version` and `chapter_number`.
- **Effective-corpus search.** Query prohibited practices with default filters. Run `.agents/skills/verify-rag/scripts/control_rag.py search --run-id "$RUN_ID" --query "prohibited AI practices social scoring" --artifact search/effective-default.json`. Exit code is `0`, `count` is between `1` and `10`, and every returned chunk carries a positive `score`, `content`, and a `citation` with `provision_id`, `document_version`, `section_type`, and `src_url`.
- **Recital reachability under default version.** Query recital rationale without setting `document_version` while filtering `section_type` to `recital`. Run `.agents/skills/verify-rag/scripts/control_rag.py search --run-id "$RUN_ID" --query "fundamental rights democracy rule of law" --section-type recital --artifact search/default-recitals.json`. Exit code is `0`, `count` is greater than `0`, `document_versions` equals `["original"]`, and `section_types` equals `["recital"]`.
- **Chapter-scoped article search.** Narrow search to Chapter `II` articles. Run `.agents/skills/verify-rag/scripts/control_rag.py search --run-id "$RUN_ID" --query "subliminal manipulative techniques" --section-type article --chapter-number II --document-version consolidated --artifact search/chapter-ii-articles.json`. Exit code is `0`, `count` is greater than `0`, and every chunk's `citation` has `document_version: "consolidated"`, `section_type: "article"`, and `chapter_number: "II"`.
- **Strict consolidated recital exclusion.** Search for recitals while pinning `document_version` to `consolidated`. Run `.agents/skills/verify-rag/scripts/control_rag.py search --run-id "$RUN_ID" --query "fundamental rights" --section-type recital --document-version consolidated --artifact search/consolidated-recitals-empty.json`. Exit code is `0` and `count` is `0`, because EUR-Lex consolidated texts omit recitals.
- **Invalid chapter filter.** Pass a non-Roman or unknown `chapter_number`. Run `.agents/skills/verify-rag/scripts/control_rag.py search --run-id "$RUN_ID" --query "high-risk" --chapter-number 99 --expect-error --artifact search/invalid-chapter-error.json`. Exit code is `0` (`expected_error: true`) and `error` rejects `'99'`.
- **Blank query rejection.** Pass a whitespace-only `query`. Run `.agents/skills/verify-rag/scripts/control_rag.py search --run-id "$RUN_ID" --query "   " --expect-error --artifact search/blank-query-error.json`. Exit code is `0` (`expected_error: true`) and `error` reports a `string_too_short` validation error for `query`.
- **Proof.** Confirm all seven JSON artifacts under `~/.cache/rag-verify/artifacts/$RUN_ID/search/` record the literal tool inputs, structured chunk payloads, and error responses.

## Gotchas

- `search_ai_act` embeds every query live through OpenAI (`EMBEDDING_MODEL`, default `text-embedding-3-small`); a missing `OPENAI_API_KEY` fails FastMCP startup at settings load, while an invalid or expired key fails the tool call even when BM25 data is present in ParadeDB.
- `chapter_number` uses uppercase Roman numerals (`I`, `II`, `III`, ..., `XIII`) and applies only to articles; combining `chapter_number` with `section_type="annex"` or `section_type="recital"` returns `0` chunks.
- Passing `document_version="consolidated"` disables automatic `original` recital inclusion. Leave `document_version` unset when searching across the full effective act.
