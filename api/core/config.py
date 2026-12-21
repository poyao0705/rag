import os
from typing import Annotated, Literal

from pydantic import BeforeValidator, Field, SecretStr, StringConstraints
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


def _normalize_log_level(value: object) -> object:
    if isinstance(value, str):
        return value.strip().upper()
    return value


NormalizedLogLevel = Annotated[LogLevel, BeforeValidator(_normalize_log_level)]
NonEmptyStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
UrlPath = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^/")]

_ENV_FILES = (
    ("../.env.testing", ".env.testing")
    if os.getenv("ENV_ID") == "testing"
    else ("../.env", ".env")
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=_ENV_FILES,
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )
    postgres_user: str
    postgres_password: SecretStr
    postgres_db: str
    postgres_host: str = "localhost"
    postgres_port: int = Field(default=5432, gt=0, le=65535)
    env_id: str = "local"
    log_level: NormalizedLogLevel = "INFO"
    openai_api_key: SecretStr
    embedding_model: NonEmptyStr = "text-embedding-3-small"
    embedding_timeout: float = Field(default=30.0, gt=0)
    embedding_max_retries: int = Field(default=3, ge=0)
    embedding_batch_size: int = Field(default=100, gt=0)
    agent_model: NonEmptyStr = "gpt-6-luna"
    agent_openai_timeout: float = Field(default=60.0, gt=0)
    agent_openai_max_retries: int = Field(default=3, ge=0)
    agent_tool_calls_limit: int = Field(default=8, gt=0)
    mcp_server_url: NonEmptyStr = "http://localhost:8001/mcp"
    mcp_host: NonEmptyStr = "127.0.0.1"
    mcp_port: int = Field(default=8001, gt=0, le=65535)
    mcp_path: UrlPath = "/mcp"
    mcp_max_retries: int = Field(default=2, ge=0)
    otel_exporter_otlp_endpoint: str = "http://localhost:6006"
    otel_capture_http_bodies: bool = True

    @property
    def postgres_url(self) -> URL:
        return URL.create(
            drivername="postgresql+psycopg",
            username=self.postgres_user,
            password=self.postgres_password.get_secret_value(),
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        )


settings = Settings.model_validate({})
os.environ.setdefault(
    "OTEL_EXPORTER_OTLP_ENDPOINT",
    settings.otel_exporter_otlp_endpoint,
)
