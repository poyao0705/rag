import logging
from typing import Any

import pytest
from pydantic import ValidationError

from core.config import Settings
from core.logging import setup_logging


def _base_settings_kwargs(**overrides: Any) -> dict[str, Any]:
    return {
        "postgres_user": "u",
        "postgres_password": "p",
        "postgres_db": "db",
        "openai_api_key": "sk-test",
        **overrides,
    }


def test_settings_normalizes_log_level_case() -> None:
    parsed = Settings(_env_file=None, **_base_settings_kwargs(log_level=" debug "))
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
        {"agent_tool_calls_limit": 0},
        {"mcp_port": 0},
        {"mcp_port": 70000},
        {"mcp_path": "mcp"},
        {"mcp_max_retries": -1},
        {"postgres_port": 0},
    ],
)
def test_settings_rejects_invalid_values(overrides: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **_base_settings_kwargs(**overrides))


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
