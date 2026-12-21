import os

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL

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
    postgres_port: int = 5432
    env_id: str = "local"
    embedding_model: str = "text-embedding-3-small"
    openai_api_key: SecretStr
    mcp_server_url: str = "http://localhost:8001/mcp"
    otel_exporter_otlp_endpoint: str = "http://localhost:6006"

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
