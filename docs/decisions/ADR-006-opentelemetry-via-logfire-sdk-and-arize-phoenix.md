# ADR-006: Vendor-Neutral OpenTelemetry Tracing via Logfire SDK and Local Arize Phoenix

## Context and Problem Statement

Debugging an agentic RAG pipeline requires inspecting full multi-step traces across FastAPI requests, agent runs, LLM calls, MCP tool invocations, and outbound HTTP requests. We want persistent local trace storage with an LLM-aware UI without vendor lock-in or tying application code to a single observability platform.

How should we instrument the application and collect traces locally?

## Considered Options

- **Logfire Python SDK (`send_to_logfire=False`) exporting standard OTLP HTTP to self-hosted Arize Phoenix** — Use `logfire` purely as an OpenTelemetry configurator and Pydantic AI / HTTPX auto-instrumentor exporting standard OTLP traces to a local Phoenix container.
- **`otel-tui` (terminal OTLP viewer)** — Lightweight, in-memory terminal viewer for live trace inspection.
- **Hosted Pydantic Logfire Cloud** — Send telemetry directly to a managed Logfire backend.
- **`arize-phoenix-otel` + manual OpenTelemetry setup** — Use Phoenix-specific registration and OpenInference instrumentors instead of `logfire`.

## Decision Outcome

Chosen option: **"Logfire Python SDK (`send_to_logfire=False`) exporting standard OTLP HTTP to self-hosted Arize Phoenix"**, because it emits standard OpenTelemetry GenAI semantic conventions with minimal boilerplate, persists traces locally in an LLM-native UI, and keeps the observability backend swappable purely via `OTEL_EXPORTER_OTLP_ENDPOINT`.

### Rationale

- **Zero vendor lock-in:** With `send_to_logfire=False`, `logfire` configures standard OpenTelemetry OTLP export and Pydantic AI GenAI instrumentation without requiring a Logfire Cloud account; switching to Logfire Cloud, Jaeger, or another OTLP collector requires only environment configuration.
- **Persistence & LLM-native inspection:** Unlike ephemeral terminal viewers (`otel-tui`), self-hosted Arize Phoenix persists traces across restarts and renders prompts, completions, token usage, and tool calls natively.
- **Lean dependency footprint:** Avoids adding Phoenix-specific SDK dependencies (`arize-phoenix-otel`) to application code by relying solely on OTLP + `logfire`.

### Consequences

- Good, because full agent, model, MCP, and HTTP traces persist locally across app and container restarts.
- Good, because application code remains backend-agnostic (standard OTLP + OTel GenAI conventions).
- Bad, because `rag_core.config` must export `OTEL_EXPORTER_OTLP_ENDPOINT` into `os.environ` before `logfire.configure()` runs (since `pydantic-settings` does not populate `os.environ` automatically).
- Bad, because running Phoenix adds a local Docker container compared to terminal-only viewers.

### Revisit Triggers

Re-evaluate this design if:

- Production deployment adopts a managed observability platform (point `OTEL_EXPORTER_OTLP_ENDPOINT` at the production collector or enable Logfire Cloud export).
- Sensitive user prompts or large MCP tool schemas must be excluded from production traces (disable prompt/parameter capture in Pydantic AI instrumentation settings and enforce scrubbing).
