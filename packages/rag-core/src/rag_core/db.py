from sqlalchemy import URL
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from rag_core.config import Settings, settings


def build_postgres_url(cfg: Settings = settings) -> URL:
    if (
        cfg.postgres_user is None
        or cfg.postgres_password is None
        or cfg.postgres_db is None
    ):
        raise ValueError(
            "POSTGRES_USER, POSTGRES_PASSWORD, and POSTGRES_DB must be set."
        )
    return URL.create(
        drivername="postgresql+psycopg",
        username=cfg.postgres_user,
        password=cfg.postgres_password.get_secret_value(),
        host=cfg.postgres_host,
        port=cfg.postgres_port,
        database=cfg.postgres_db,
    )


def create_db_engine() -> AsyncEngine:
    return create_async_engine(build_postgres_url(), pool_pre_ping=True)


def create_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)
