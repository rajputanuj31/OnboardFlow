"""Typed application settings: the single source of configuration for OnboardFlow.

Every tunable value (URLs, model names, budgets, chunk sizes, k values, limits) lives
here, grouped by area, and is read from environment variables. Nested groups use a
double-underscore delimiter, e.g. ``DATABASE__URL`` or ``DEMO__DAILY_BUDGET_USD``.

Rules:
- Add new knobs here, never as module-level constants or ad-hoc ``os.getenv`` calls.
- Secrets are ``SecretStr`` so they never appear in logs, reprs or ``public_config()``.
- ``public_config()`` is what eval runs and traces record as "the config used".
- The committed ``.env.example`` is generated from this module
  (``python -m onboardflow.settings > ../../.env.example``) and a test fails if it drifts.
"""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import AnyHttpUrl, BaseModel, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# apps/api/src/onboardflow/settings.py -> repo root is four levels up from this package.
REPO_ROOT = Path(__file__).resolve().parents[4]
ENV_FILE = REPO_ROOT / ".env"


class Environment(StrEnum):
    LOCAL = "local"
    TEST = "test"
    STAGING = "staging"
    PRODUCTION = "production"


class DatabaseSettings(BaseModel):
    url: SecretStr = Field(
        description=(
            "Async SQLAlchemy URL for Postgres, "
            "e.g. postgresql+asyncpg://user:password@localhost:5432/onboardflow"
        ),
    )
    pool_size: int = Field(default=5, ge=1, le=50, description="Connection pool size.")
    connect_timeout_s: float = Field(
        default=3.0, gt=0, description="Timeout for opening a connection, in seconds."
    )

    @field_validator("url")
    @classmethod
    def _require_asyncpg(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().startswith("postgresql+asyncpg://"):
            raise ValueError("DATABASE__URL must use the async driver: postgresql+asyncpg://...")
        return value


class GitHubSettings(BaseModel):
    api_url: AnyHttpUrl = Field(
        default=AnyHttpUrl("https://api.github.com"), description="GitHub REST API base URL."
    )
    token: SecretStr | None = Field(
        default=None,
        description=(
            "Optional server token, used only for server-owned metadata lookups (higher rate "
            "limit). Never used to clone user-supplied repositories."
        ),
    )
    timeout_s: float = Field(default=10.0, gt=0, description="GitHub API request timeout.")

    @field_validator("token", mode="before")
    @classmethod
    def _blank_means_unset(cls, value: object) -> object:
        return None if value == "" else value


class IngestSettings(BaseModel):
    data_dir: Path = Field(
        default=REPO_ROOT / ".data" / "repos", description="Where snapshot checkouts are stored."
    )
    clone_timeout_s: float = Field(default=120.0, gt=0, description="Hard timeout for git.")
    max_repo_mb: int = Field(
        default=200, gt=0, description="Reject repos larger than this (GitHub-reported size)."
    )
    max_files: int = Field(default=20_000, gt=0, description="Reject snapshots with more files.")
    max_total_mb: int = Field(
        default=500, gt=0, description="Reject checkouts larger than this on disk."
    )
    max_indexed_file_kb: int = Field(
        default=1024, gt=0, description="Larger files are kept for grep but not indexed."
    )
    repo_adds_per_hour: int = Field(
        default=30, ge=1, description="POST /repos calls allowed per visitor (IP) per hour."
    )
    cleanup_after_days: float = Field(
        default=7.0,
        gt=0,
        description="Delete a snapshot's files after this long unused (re-downloaded on demand).",
    )
    cleanup_interval_s: float = Field(
        default=3600.0, gt=0, description="How often a worker looks for unused snapshots."
    )

    @field_validator("data_dir")
    @classmethod
    def _relative_to_repo_root(cls, value: Path) -> Path:
        return value if value.is_absolute() else REPO_ROOT / value


class DemoSettings(BaseModel):
    """The server's own OpenAI key answers questions about one demo repository only, within a
    daily budget. Every other repository needs the visitor's own key (sent per request,
    never stored)."""

    repo: str = Field(
        default="psf/requests",
        description="owner/name answered with the server key. Empty: no demo, keys required.",
    )
    daily_budget_usd: float = Field(
        default=2.0, ge=0, description="Server-key spend per UTC day before the demo pauses."
    )
    questions_per_hour: int = Field(
        default=20, ge=1, description="Server-key questions allowed per visitor (IP) per hour."
    )


class WorkerSettings(BaseModel):
    poll_interval_s: float = Field(default=1.0, gt=0, description="Idle wait between job polls.")
    lease_s: float = Field(
        default=60.0, gt=0, description="A job whose lease expires is reclaimed by any worker."
    )
    max_attempts: int = Field(default=3, ge=1, description="Attempts before a job fails.")
    retry_backoff_s: float = Field(default=5.0, ge=0, description="Base retry delay (doubles).")


class OpenAISettings(BaseModel):
    timeout_s: float = Field(default=120.0, gt=0, description="Per-request timeout.")


class AgentSettings(BaseModel):
    model: str = Field(default="gpt-6.1-terra", description="Model that answers questions.")
    effort: str = Field(default="medium", description="Reasoning effort: low|medium|high.")
    router_model: str = Field(default="gpt-6-luna", description="Small model that routes.")
    summary_model: str = Field(default="gpt-6-luna", description="Model that compacts history.")
    max_tool_calls: int = Field(default=12, ge=1, description="Tool calls per question.")
    max_turns: int = Field(default=10, ge=1, description="Model turns per question.")
    max_total_tokens: int = Field(
        default=150_000, gt=0, description="Input+output tokens per question before stopping."
    )
    max_output_tokens: int = Field(default=6000, gt=0, description="Output tokens per turn.")
    timeout_s: float = Field(default=120.0, gt=0, description="Wall-clock limit per question.")
    tool_output_max_chars: int = Field(
        default=8000, gt=0, description="Tool results longer than this are truncated."
    )
    history_turns: int = Field(
        default=6, ge=0, description="Recent messages kept verbatim; older ones are summarised."
    )
    max_question_chars: int = Field(
        default=12_000, gt=0, description="Longest accepted question (users paste stack traces)."
    )


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        env_nested_delimiter="__",
        extra="ignore",
        frozen=True,
    )

    environment: Environment = Field(
        default=Environment.LOCAL, description="local | test | staging | production"
    )
    log_level: str = Field(default="INFO", description="Python logging level.")
    cors_origins: list[str] = Field(
        default=["http://localhost:3000"],
        description='Allowed browser origins, as a JSON list: ["https://app.example.com"]',
    )
    openai_api_key: SecretStr | None = Field(
        default=None, description="OpenAI API key, server side (the standard OPENAI_API_KEY)."
    )
    proxy_secret: SecretStr | None = Field(
        default=None,
        description=(
            "Shared with the web app (its API_PROXY_SECRET). Only requests carrying it may say "
            "which visitor they are for; others are limited by their own address."
        ),
    )
    database: DatabaseSettings
    github: GitHubSettings = GitHubSettings()
    ingest: IngestSettings = IngestSettings()
    worker: WorkerSettings = WorkerSettings()
    openai: OpenAISettings = OpenAISettings()
    agent: AgentSettings = AgentSettings()
    demo: DemoSettings = DemoSettings()

    @field_validator("openai_api_key", "proxy_secret", mode="before")
    @classmethod
    def _blank_key_means_unset(cls, value: object) -> object:
        return None if value == "" else value

    def public_config(self) -> dict[str, Any]:
        """Config safe to log or store with an eval run: secrets are masked."""
        return self.model_dump(mode="json")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Load settings once per process. Raises a ValidationError naming any missing value."""
    return Settings()  # required values come from the environment


def render_env_example() -> str:
    """Render ``.env.example`` from the Settings schema (keeps docs and code in sync)."""
    lines = [
        "# Generated from apps/api/src/onboardflow/settings.py. Do not edit by hand:",
        "#   make env-example",
        "",
    ]

    def emit(model: type[BaseModel], prefix: str) -> None:
        for name, field in model.model_fields.items():
            annotation = field.annotation
            key = f"{prefix}{name}".upper()
            if isinstance(annotation, type) and issubclass(annotation, BaseModel):
                lines.append(f"# --- {name} ---")
                emit(annotation, f"{prefix}{name}__")
                continue
            if field.description:
                lines.append(f"# {field.description}")
            if field.is_required():
                lines.append("# (required)")
                lines.append(f"{key}=")
            else:
                default = field.get_default(call_default_factory=True)
                lines.append(f"{key}={_format_default(default)}")
            lines.append("")

    emit(Settings, "")
    return "\n".join(lines).rstrip() + "\n"


def _format_default(value: object) -> str:
    if value is None or isinstance(value, SecretStr):
        return ""
    if isinstance(value, Path):
        # Never write this machine's absolute paths into the committed example.
        return (
            value.relative_to(REPO_ROOT).as_posix()
            if value.is_relative_to(REPO_ROOT)
            else str(value)
        )
    if isinstance(value, StrEnum):
        return value.value
    if isinstance(value, list):
        import json

        return json.dumps(value)
    return str(value)


if __name__ == "__main__":
    print(render_env_example(), end="")
