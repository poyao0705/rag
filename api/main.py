from fastapi import FastAPI
from sqlalchemy import text

from core.deps import DbSessionDep, HttpClientDep
from core.lifespan import lifespan
from routers import api

app = FastAPI(lifespan=lifespan)
app.include_router(api.router)


@app.get("/")
def main():
    return {"message": "Hello World"}


@app.get("/health")
async def health(session: DbSessionDep, http_client: HttpClientDep):
    db_ok = await session.scalar(text("SELECT 1")) == 1
    return {"status": "ok", "db": db_ok, "http_open": not http_client.is_closed}
