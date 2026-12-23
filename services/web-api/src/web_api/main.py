import time
from collections.abc import Awaitable, Callable

import httpx
import logfire
import structlog
from asgi_correlation_id import CorrelationIdMiddleware, correlation_id
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from mcp.shared.exceptions import MCPError
from structlog.contextvars import bind_contextvars, clear_contextvars

from rag_core.config import settings
from web_api.deps import McpToolsetDep
from web_api.lifespan import lifespan
from web_api.routers import api

logger = structlog.get_logger()

logfire.configure(
    send_to_logfire=False,
    metrics=False,
    environment=settings.env_id,
)
logfire.instrument_pydantic_ai()
logfire.instrument_httpx(capture_all=settings.otel_capture_http_bodies)

app = FastAPI(lifespan=lifespan)
app.include_router(api.router)


@app.middleware("http")
async def log_request(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    clear_contextvars()
    bind_contextvars(correlation_id=correlation_id.get())

    start_time = time.perf_counter()
    response = await call_next(request)
    response_time = time.perf_counter() - start_time

    logger.info(
        "request",
        method=request.method,
        path=request.url.path,
        status=response.status_code,
        response_time=f"{response_time:.3f}s",
    )

    return response


app.add_middleware(CorrelationIdMiddleware)


@app.get("/health")
async def health(mcp_toolset: McpToolsetDep) -> JSONResponse:
    try:
        tools = await mcp_toolset.client.list_tools(cache_mode="bypass")
    except (httpx.HTTPError, MCPError, OSError, RuntimeError, TimeoutError) as exc:
        logger.warning("health_check_failed", error=str(exc))
        return JSONResponse(
            status_code=503,
            content={"status": "error", "mcp_ok": False},
        )
    else:
        return JSONResponse(
            status_code=200,
            content={"status": "ok", "mcp_ok": True, "mcp_tools": len(tools)},
        )
