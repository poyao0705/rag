import os
import time

import logfire
import structlog
from asgi_correlation_id import CorrelationIdMiddleware, correlation_id
from fastapi import FastAPI
from sqlalchemy import text
from structlog.contextvars import bind_contextvars, clear_contextvars

from core.config import settings
from core.deps import DbSessionDep, HttpClientDep
from core.lifespan import lifespan
from routers import api

env_id = settings.env_id

logger = structlog.get_logger()

os.environ.setdefault(
    "OTEL_EXPORTER_OTLP_ENDPOINT",
    settings.otel_exporter_otlp_endpoint,
)
logfire.configure(send_to_logfire=False, metrics=False)
logfire.instrument_pydantic_ai()
logfire.instrument_httpx(capture_all=True)

app = FastAPI(lifespan=lifespan)
app.include_router(api.router)


@app.middleware("http")
async def log_request(request, call_next):
    # Bind correlation ID to the context
    clear_contextvars()
    bind_contextvars(correlation_id=correlation_id.get())

    # Measure response time
    start_time = time.perf_counter()
    response = await call_next(request)
    response_time = time.perf_counter() - start_time

    # Log request details
    logger.info(
        "request",
        method=request.method,
        path=request.url.path,
        status=response.status_code,
        response_time=f"{response_time:.3f}s",
    )

    return response


app.add_middleware(CorrelationIdMiddleware)


@app.get("/")
def main():
    return {"message": "Hello World"}


@app.get("/health")
async def health(session: DbSessionDep, http_client: HttpClientDep):
    db_ok = await session.scalar(text("SELECT 1")) == 1
    return {"status": "ok", "db": db_ok, "http_open": not http_client.is_closed}
