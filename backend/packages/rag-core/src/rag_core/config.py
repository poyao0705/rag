import os
from typing import Annotated, Literal, Self

from pydantic import (
    BeforeValidator,
    Field,
    SecretStr,
    StringConstraints,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


def _normalize_log_level(value: object) -> object:
    if isinstance(value, str):
        return value.strip().upper()
    return value


NormalizedLogLevel = Annotated[LogLevel, BeforeValidator(_normalize_log_level)]
NonEmptyStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
UrlPath = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^/")]

_ENV_FILES = (
    ("../../../.env.testing", "../../.env.testing", "../.env.testing", ".env.testing")
    if os.getenv("ENV_ID") == "testing"
    else ("../../../.env", "../../.env", "../.env", ".env")
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=_ENV_FILES,
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )
    postgres_user: NonEmptyStr | None = None
    postgres_password: SecretStr | None = None
    postgres_db: NonEmptyStr | None = None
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
    agent_request_limit: int = Field(default=12, gt=0)
    agent_tool_calls_limit: int = Field(default=8, gt=0)
    agent_input_tokens_limit: int = Field(default=250_000, gt=0)
    agent_total_tokens_limit: int = Field(default=300_000, gt=0)
    mcp_server_url: NonEmptyStr = "http://localhost:8001/mcp"
    mcp_host: NonEmptyStr = "127.0.0.1"
    mcp_port: int = Field(default=8001, gt=0, le=65535)
    mcp_path: UrlPath = "/mcp"
    mcp_max_retries: int = Field(default=2, ge=0)
    mcp_tools_cache_ttl: int = Field(default=60, gt=0)
    otel_exporter_otlp_endpoint: str = "http://localhost:6006"
    otel_capture_http_bodies: bool = True

    @model_validator(mode="after")
    def _validate_agent_token_limits(self) -> Self:
        if self.agent_input_tokens_limit > self.agent_total_tokens_limit:
            raise ValueError(
                "agent_input_tokens_limit must be <= agent_total_tokens_limit"
            )
        return self


settings = Settings.model_validate({})
if settings.env_id != "testing" and settings.otel_exporter_otlp_endpoint:
    os.environ.setdefault(
        "OTEL_EXPORTER_OTLP_ENDPOINT",
        settings.otel_exporter_otlp_endpoint,
    )
