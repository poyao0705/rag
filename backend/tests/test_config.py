import logging
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from rag_core.config import Settings
from rag_core.db import build_postgres_url
from rag_core.logging import setup_logging


def _base_settings_kwargs(**overrides: Any) -> dict[str, Any]:
    return {
        "postgres_user": "u",
        "postgres_password": "p",
        "postgres_db": "db",
        "openai_api_key": "sk-test",
        **overrides,
    }


def test_settings_normalizes_log_level_case() -> None:
    parsed = Settings.model_validate(_base_settings_kwargs(log_level=" debug "))
    assert parsed.log_level == "DEBUG"


@pytest.mark.parametrize(
    "overrides",
    [
        {"log_level": "VERBOSE"},
        {"embedding_timeout": 0},
        {"embedding_max_retries": -1},
        {"embedding_batch_size": 0},
        {"agent_model": "   "},
        {"agent_openai_timeout": -5.0},
        {"agent_openai_max_retries": -1},
        {"agent_request_limit": 0},
        {"agent_tool_calls_limit": 0},
        {"agent_input_tokens_limit": 0},
        {"agent_total_tokens_limit": 0},
        {"agent_input_tokens_limit": 400_000, "agent_total_tokens_limit": 300_000},
        {"mcp_port": 0},
        {"mcp_port": 70000},
        {"mcp_path": "mcp"},
        {"mcp_max_retries": -1},
        {"mcp_tools_cache_ttl": 0},
        {"mcp_tools_cache_ttl": -10},
        {"postgres_port": 0},
    ],
)
def test_settings_rejects_invalid_values(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        Settings.model_validate(_base_settings_kwargs(**overrides))


def test_setup_logging_applies_configured_log_level() -> None:
    root_logger = logging.getLogger()
    original_level = root_logger.level
    original_handlers = list(root_logger.handlers)
    try:
        setup_logging(env_id="local", log_level="DEBUG")
        assert root_logger.level == logging.DEBUG
    finally:
        root_logger.handlers = original_handlers
        root_logger.setLevel(original_level)


def test_settings_allows_missing_postgres_credentials(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    isolated = tmp_path / "a" / "b"
    isolated.mkdir(parents=True)
    monkeypatch.chdir(isolated)
    for var in ("POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB"):
        monkeypatch.delenv(var, raising=False)
    parsed = Settings.model_validate({"openai_api_key": "sk-test"})
    assert parsed.postgres_user is None
    assert parsed.postgres_password is None
    assert parsed.postgres_db is None


def test_build_postgres_url_requires_credentials() -> None:
    cfg = Settings.model_validate(
        {
            "openai_api_key": "sk-test",
            "postgres_user": None,
            "postgres_password": None,
            "postgres_db": None,
        }
    )
    with pytest.raises(ValueError, match="POSTGRES_USER"):
        build_postgres_url(cfg)
