import time
from collections.abc import Awaitable, Callable

import httpx
import logfire
import structlog
from asgi_correlation_id import CorrelationIdMiddleware, correlation_id
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from mcp.shared.exceptions import MCPError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from structlog.contextvars import bind_contextvars, clear_contextvars

from rag_core.config import settings
from web_api.deps import DbSessionDep, McpToolsetDep
from web_api.lifespan import lifespan
from web_api.routers import api

logger = structlog.get_logger()

if settings.env_id != "testing" and settings.otel_exporter_otlp_endpoint:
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
async def health(
    mcp_toolset: McpToolsetDep,
    db_session: DbSessionDep,
) -> JSONResponse:
    mcp_ok = False
    mcp_tools: int | None = None
    try:
        tools = await mcp_toolset.client.list_tools(cache_mode="bypass")
        mcp_ok = True
        mcp_tools = len(tools)
    except (httpx.HTTPError, MCPError, OSError, RuntimeError, TimeoutError) as exc:
        logger.warning("health_check_mcp_failed", error=str(exc))

    db_ok = False
    try:
        await db_session.scalar(text("SELECT 1"))
        db_ok = True
    except (OSError, SQLAlchemyError, RuntimeError, TimeoutError) as exc:
        logger.warning("health_check_db_failed", error=str(exc))

    if mcp_ok and db_ok:
        return JSONResponse(
            status_code=200,
            content={
                "status": "ok",
                "mcp_ok": True,
                "db_ok": True,
                "mcp_tools": mcp_tools,
            },
        )
    return JSONResponse(
        status_code=503,
        content={"status": "error", "mcp_ok": mcp_ok, "db_ok": db_ok},
    )
