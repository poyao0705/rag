# ADR-010: Frontend Chat BFF Proxy, Direct `UIMessage.parts` Rendering, and UI Stack

## Context and Problem Statement

The TanStack Start frontend (`frontend/`, ADR-009) consumes FastAPI's Vercel AI SDK v7 SSE endpoint (`POST /api/chats`) and renders live tool/reasoning traces, streaming Markdown with clickable `[cite:<provision_id>]` markers (ADR-005), and a slide-over drawer displaying canonical EU AI Act provisions (`GET /api/provisions/{provision_id}`).

How should the frontend connect to `web-api`, consume the chat stream and citation data, and choose its core chat/Markdown/UI primitive dependencies without building fragile custom protocol layers or exposing backend topology?

## Considered Options

- **TanStack Start BFF proxy + direct Vercel AI SDK `UIMessage.parts` + on-demand `GET /api/provisions/{id}` + `@ai-sdk/react` / `streamdown` / `react-aria-components`** — Proxy `/api/chat` and `/api/provisions/$provisionId` through TanStack Start server routes (`fetchBackend`), render standard `UIMessage.parts` directly via `useChat` and `ChainOfThought`, fetch full provisions lazily on click via TanStack Query, and build UI on `streamdown` (with whitelisted `<cite-ref>`) and React Aria shadcn primitives.
- **Direct browser-to-`web-api` calls with CORS** — Expose `web-api` directly to the browser, configure CORS allowlists in FastAPI, and embed the backend origin in client config.
- **Custom `data-citations` SSE chunks + frontend `chat-trace` normalizer** — Emit bespoke `data-*` citation payloads from `web-api` tool calls and maintain a frontend adapter translating MCP tool inputs/outputs and `data-citations` parts into custom trace models.
- **Hand-rolled SSE client + standard `react-markdown` + Radix/Base UI primitives** — Parse `fetch` SSE streams manually, render streamed tokens through `react-markdown` with regex replacement, and use Radix or Base UI for interactive primitives.

## Decision Outcome

Chosen option: **"TanStack Start BFF proxy + direct Vercel AI SDK `UIMessage.parts` + on-demand `GET /api/provisions/{id}` + `@ai-sdk/react` / `streamdown` / `react-aria-components`"**, because it keeps `web-api` private with zero CORS setup, stays strictly on the native Vercel AI Data Stream Protocol without a bespoke translation layer, keeps streamed chat history compact, and delegates streaming Markdown and accessibility-critical primitives to purpose-built libraries.

### Rationale

- **Same-origin BFF proxy over direct CORS:** Routing `/api/chat` and `/api/provisions/$provisionId` through TanStack Start server routes (`frontend/src/server/backend-proxy.ts`) eliminates CORS allowlists, preflight `OPTIONS` round trips on streaming `POST` requests, and per-environment origin drift. `web-api` stays on a private network with upstream URLs and future credentials/auth cookies held strictly on the server, at negligible marginal cost since TanStack Start already runs a server runtime.
- **Native `UIMessage.parts` over a custom `data-citations` / `chat-trace` adapter:** Pydantic AI's `VercelAIAdapter` natively speaks the Vercel AI Data Stream Protocol (`text`, tool parts, `reasoning`, `data-model-response-rejected`). An earlier `data-citations` + `chat-trace` adapter required intercepting tool returns in Python, typing custom `data-*` schemas in TypeScript, and reconciling parts on every render—fragile glue that breaks on library upgrades. Rendering standard `UIMessage.parts` directly removes that translation layer.
- **On-demand `GET /api/provisions/{id}` over inline streamed payloads:** Persistent `data-*` parts are stored in `message.parts` and re-sent with client-held conversation history on every subsequent turn, bloating payloads even when the user never inspects a citation. Keeping only lightweight `[cite:<id>]` markers in the stream and fetching canonical provisions lazily via `GET /api/provisions/{id}` (cached in TanStack Query with `staleTime: Infinity`) decouples chat history from the DB schema and guarantees `ProvisionSheet` always renders authoritative provision text.
- **Purpose-built UI and streaming dependencies:**
  - **`@ai-sdk/react` (`useChat`):** Natively handles `fetch`-based SSE streaming (supporting `POST` bodies unlike `EventSource`), incremental `UIMessage.parts` state, status transitions, and cancellation against `VercelAIAdapter`.
  - **`streamdown` with whitelisted `<cite-ref>`:** Handles token-by-token streaming of unterminated Markdown syntax (via `remend`), memoized updates, and `rehype-harden` security defaults, avoiding mid-stream flicker from standard `react-markdown`. Whitelisting `cite-ref` in `allowedTags` + `components` maps inline citations cleanly to React buttons without allowing arbitrary HTML.
  - **`react-aria-components` (React Aria shadcn base):** Provides stricter built-in WAI-ARIA compliance, consistent cross-device press and keyboard focus management (important when opening `ProvisionSheet` drawers from inline citation triggers), broader complex-component coverage (tables, trees), and lower-level hooks when custom interactive behavior is needed.

### Consequences

- Good, because `web-api` requires no CORS configuration or public browser exposure, and TanStack Start provides a single server boundary for future auth cookies, rate limiting, and tracing headers.
- Good, because chat streams and multi-turn message histories stay small, with canonical provision text loaded lazily and cached on demand.
- Good, because dropping custom `data-citations` / `chat-trace` parsing removes a tight coupling point between Pydantic AI and Vercel AI SDK upgrades.
- Bad, because every frontend chat and provision request traverses an extra server hop through TanStack Start (which must stay streaming-safe and strip hop-by-hop encoding headers).
- Bad, because rendering generic `UIMessage` tool parts trades away per-tool custom trace copy and inline citation badges inside `ChainOfThought` rows, and inspecting a citation requires an extra HTTP request on first click.
- Bad, because `react-aria-components` and `streamdown` add frontend bundle dependencies tied to React Aria and Vercel AI SDK conventions.

### Revisit Triggers

Re-evaluate this design if:

- The frontend is deployed as a purely static SPA without a server runtime (switch to direct `web-api` calls with strict CORS or place a reverse proxy in front of both).
- Product requirements demand rich per-tool trace visualizations or hover previews of citation metadata without a click-triggered fetch (introduce a minimal versioned `data-*` contract or lightweight batch metadata endpoint).
- Server-side chat persistence moves conversation history management off the client (re-evaluate how message parts and provision references are stored and hydrated).
