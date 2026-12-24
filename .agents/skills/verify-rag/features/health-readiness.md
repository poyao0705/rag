# Health and MCP readiness

Health readiness lets an HTTP client or load balancer verify not only that the FastAPI server is listening, but that it can actively connect to the FastMCP server and list all three EU AI Act tools.

## Sub-features

- `health-ok` returns HTTP `200` with live MCP tool count when FastMCP is reachable.
- `health-correlation-id` attaches an `x-request-id` response header to every health check response.
- `health-mcp-down` returns HTTP `503` with `mcp_ok: false` when FastMCP stops answering.
- `health-mcp-recovered` returns HTTP `200` again once FastMCP and FastAPI restart to re-establish the lifespan MCP session.

## How to get to it (user POV)

- Send `GET /health` to the FastAPI HTTP server (for example `curl -i http://127.0.0.1:8000/health`).

## Driving it with control_rag.py

Preconditions:

- An isolated stack is running for `$RUN_ID`.
- `.agents/skills/verify-rag/scripts/control_rag.py doctor --run-id "$RUN_ID"` reports `"ok": true`.

- **Healthy readiness.** Request `/health` while both servers are running. Run `.agents/skills/verify-rag/scripts/control_rag.py health --run-id "$RUN_ID" --expect-status 200 --artifact health/healthy-200.json`. Exit code is `0`, `status_code` is `200`, `x_request_id` is non-empty, and `body` equals `{"status": "ok", "mcp_ok": true, "mcp_tools": 3}`.
- **MCP outage.** Stop only this run's FastMCP child process and request `/health` again. Run `.agents/skills/verify-rag/scripts/control_rag.py stop-mcp --run-id "$RUN_ID"` followed by `.agents/skills/verify-rag/scripts/control_rag.py health --run-id "$RUN_ID" --expect-status 503 --artifact health/degraded-503.json`. Exit code is `0`, `status_code` is `503`, and `body` equals `{"status": "error", "mcp_ok": false}`.
- **MCP recovery.** Restart FastMCP on the same port, then restart FastAPI so its ASGI lifespan opens a fresh MCP session, and re-check `/health`. Run `.agents/skills/verify-rag/scripts/control_rag.py start-mcp --run-id "$RUN_ID"` followed by `.agents/skills/verify-rag/scripts/control_rag.py restart-api --run-id "$RUN_ID"` and `.agents/skills/verify-rag/scripts/control_rag.py health --run-id "$RUN_ID" --expect-status 200 --artifact health/recovered-200.json`. Exit code is `0`, `status_code` is `200`, and `body` equals `{"status": "ok", "mcp_ok": true, "mcp_tools": 3}`.
- **Proof.** Re-run `.agents/skills/verify-rag/scripts/control_rag.py doctor --run-id "$RUN_ID" --artifact health/post-recovery-doctor.json` and confirm all four artifacts exist under `~/.cache/rag-verify/artifacts/$RUN_ID/health/` showing the `200` → `503` → `200` transition.

## Gotchas

- FastAPI enters a single persistent `MCPToolset` client session during ASGI startup (`lifespan`); once FastMCP drops, restarting FastMCP alone does not reconnect FastAPI's held session. Always run `restart-api` after `start-mcp` before reusing `$RUN_ID` for subsequent features.
- The first `GET /health` probe after `stop-mcp` catches `MCPError("Connection closed")` and returns `503`. Once the FastMCP client's background session task finishes unwinding, subsequent probes raise `httpx2.ConnectError`, which currently escapes `backend/services/web-api/src/web_api/main.py`'s `except (httpx.HTTPError, MCPError, OSError, RuntimeError, TimeoutError)` handler and returns `500` until FastAPI restarts.
- `GET /health` does not run a database query itself; a `200` proves FastAPI-to-FastMCP connectivity and tool registration, while `doctor` or `search` proves ParadeDB liveness.
