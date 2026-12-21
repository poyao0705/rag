# ADR-006: OpenTelemetry Tracing via Logfire SDK Exporting to Local Arize Phoenix

## Context and Problem Statement

Debugging an agentic RAG pipeline requires inspecting full multi-step traces: FastAPI requests, `invoke_agent` runs, `chat` model calls (`gen_ai.input.messages`, `gen_ai.output.messages`, token usage), MCP tool calls (`execute_tool`), and raw HTTP requests to OpenAI. We want local, persistent trace storage across restarts without vendor lock-in or tying application code to a single observability platform.

How should we instrument the Python backend and store/view traces locally?

## Considered Options

- **Logfire Python SDK (`send_to_logfire=False`) exporting standard OTLP HTTP to self-hosted Arize Phoenix** — Configure OpenTelemetry via `logfire.configure(send_to_logfire=False)`, `logfire.instrument_pydantic_ai()`, and `logfire.instrument_httpx(capture_all=settings.otel_capture_http_bodies)` (default `True`, configurable via `OTEL_CAPTURE_HTTP_BODIES`) exporting to Phoenix (`http://localhost:6006/v1/traces`) with a persistent Docker volume in `compose.override.yaml`.
- **`otel-tui` (terminal OTLP viewer)** — Lightweight terminal UI listening on `:4318` for live trace inspection.
- **Hosted Pydantic Logfire Cloud** — Send telemetry to `logfire.pydantic.dev` using a Logfire write token.
- **`arize-phoenix-otel` (`phoenix.otel.register`) + manual OpenTelemetry setup** — Replace the `logfire` SDK with Phoenix-specific registration and OpenInference instrumentors.

## Decision Outcome

Chosen option: **"Logfire Python SDK (`send_to_logfire=False`) exporting standard OTLP HTTP to self-hosted Arize Phoenix"**, because it uses standard OpenTelemetry GenAI semantic conventions (`version=5`), persists traces locally across restarts with an LLM-aware UI, and allows swapping backends purely via `OTEL_EXPORTER_OTLP_ENDPOINT`.

### Rationale

- **Open-standard transport, zero lock-in:** `logfire.configure(send_to_logfire=False)` acts purely as an OpenTelemetry SDK configurator + auto-instrumentor. When `OTEL_EXPORTER_OTLP_ENDPOINT` (defaulting to `http://localhost:6006`) is exported to `os.environ` in `api/core/config.py` (since `pydantic-settings` does not populate `os.environ`), Logfire attaches a standard `OTLPSpanExporter` sending OTLP Protobuf over HTTP to `/v1/traces`.
- **Persistence & LLM-native UI:** Unlike `otel-tui` (in-memory only, lost on exit, displays `gen_ai.*` messages as raw JSON), Arize Phoenix persists traces in a Docker volume (`phoenix_data:/phoenix`) and renders prompts, completions, latency, and tool calls cleanly.
- **Minimal dependencies & dual compatibility:** Reuses `pydantic-ai-slim[logfire]` already installed in `api/pyproject.toml` without adding `arize-phoenix-otel`, and switching to Logfire Cloud, Jaeger, or `otel-tui` later requires only changing environment variables.
- **Local dev ergonomics:** `compose.override.yaml` binds Phoenix strictly to `127.0.0.1:6006` with `PHOENIX_ENABLE_AUTH: "false"` so local OTLP export and UI access need no auth tokens (while `compose.yaml` stays minimal).

### Consequences

- Good, because full agent, model, MCP, and HTTPX traces persist locally across app and container restarts.
- Good, because the application stays backend-agnostic (standard OTLP + OTel GenAI semantic conventions).
- Good, because `logfire.configure()` + `instrument_pydantic_ai()` captures prompts/completions/tool args automatically with minimal boilerplate.
- Bad, because `api/core/config.py` must explicitly copy `settings.otel_exporter_otlp_endpoint` into `os.environ` before `logfire.configure()`, and `.env` changes require restarting `fastapi dev` to take effect.
- Bad, because Phoenix adds a local container footprint compared to terminal-only `otel-tui`, and `logfire` scrubbing is enabled by default unless turned off locally.

### Revisit Triggers

Re-evaluate this design if:

- Production deployment requires a managed observability platform (enable `send_to_logfire="if-token-present"` or point `OTEL_EXPORTER_OTLP_ENDPOINT` at the production collector with auth headers).
- Large MCP tool schemas inflate trace payloads (configure `Agent.instrument_all(InstrumentationSettings(include_model_request_parameters=False))`).
- Sensitive user data must be excluded from production telemetry (set `InstrumentationSettings(include_content=False)` and keep scrubbing enabled).
