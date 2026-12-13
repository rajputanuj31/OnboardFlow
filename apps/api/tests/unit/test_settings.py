from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from onboardflow.settings import REPO_ROOT, Environment, Settings, render_env_example
from tests.unit.constants import TEST_DB_URL


def test_missing_database_url_fails_loudly() -> None:
    with pytest.raises(ValidationError) as exc_info:
        Settings(_env_file=None)
    assert "database" in str(exc_info.value)


def test_reads_nested_values_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE__URL", TEST_DB_URL)
    monkeypatch.setenv("DATABASE__POOL_SIZE", "7")
    monkeypatch.setenv("DEMO__REPO", "pallets/flask")
    monkeypatch.setenv("ENVIRONMENT", "staging")
    monkeypatch.setenv("CORS_ORIGINS", '["https://a.example", "https://b.example"]')

    settings = Settings(_env_file=None)

    assert settings.database.url.get_secret_value() == TEST_DB_URL
    assert settings.database.pool_size == 7
    assert settings.demo.repo == "pallets/flask"
    assert settings.environment is Environment.STAGING
    assert settings.cors_origins == ["https://a.example", "https://b.example"]


def test_rejects_sync_postgres_driver(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE__URL", "postgresql://u:p@localhost:5432/db")
    with pytest.raises(ValidationError, match="asyncpg"):
        Settings(_env_file=None)


def test_public_config_masks_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE__URL", TEST_DB_URL)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-server-secret-key")
    settings = Settings(_env_file=None)

    dumped = json.dumps(settings.public_config())

    assert "s3cret-pw" not in dumped
    assert "sk-server-secret-key" not in dumped
    assert "s3cret-pw" not in repr(settings)


def test_env_example_matches_settings_schema() -> None:
    """The committed .env.example is generated; regenerate with `make env-example`."""
    committed = (REPO_ROOT / ".env.example").read_text(encoding="utf-8")
    assert committed == render_env_example()


def test_env_example_lists_every_required_key() -> None:
    rendered = render_env_example()
    assert "DATABASE__URL=\n" in rendered
    assert "DEMO__DAILY_BUDGET_USD=2.0" in rendered


def test_committed_openapi_schema_is_current() -> None:
    from onboardflow.openapi import render

    committed = Path(__file__).parents[3] / "web" / "openapi.json"
    assert committed.read_text() == render(), "API changed: run `make web-types`"
