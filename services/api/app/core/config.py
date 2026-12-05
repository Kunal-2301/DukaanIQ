"""Environment-driven configuration. Every deployment (dev, edge server, cloud) is configured via env vars."""

import os
import re
from collections.abc import Iterable, MutableMapping
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Repo-root .env (development checkout: services/api/app/core/config.py -> repo root), then ./.env. In containers the
# path is shallower and configuration comes from the environment.
_PARENTS = Path(__file__).resolve().parents
_ENV_FILES: tuple[str | Path, ...] = ((_PARENTS[4] / ".env",) if len(_PARENTS) > 4 else ()) + (".env",)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=_ENV_FILES, extra="ignore", env_file_encoding="utf-8")

    environment: Literal["development", "test", "production"] = "development"
    deployment_mode: Literal["cloud", "edge"] = "cloud"
    api_prefix: str = "/api/v1"

    database_url: str = "postgresql+psycopg://dukaaniq_app:dukaaniq_app_dev@localhost:5433/dukaaniq"
    database_admin_url: str = "postgresql+psycopg://dukaaniq_admin:dukaaniq_admin_dev@localhost:5433/dukaaniq"
    db_pool_size: int = 10
    redis_url: str = "redis://localhost:6380/0"
    celery_always_eager: bool = False  # run background jobs inline (tests / single-process edge installs)
    jobs_inline: bool = False  # API runs forecast jobs synchronously instead of queueing
    celery_beat_schedule_file: str = "celerybeat-schedule"  # must be writable by the worker (image: /data/celery/...)

    jwt_secret: str = "change-me-in-every-environment"  # noqa: S105 - dev default; refused in production by get_settings()
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 30
    refresh_token_days: int = 14
    cors_origins: str = "http://localhost:3000"
    login_rate_limit_per_minute: int = 10

    storage_backend: Literal["local", "s3"] = "local"
    storage_local_path: str = "./.data/objects"
    s3_endpoint_url: str = ""
    s3_bucket: str = ""
    s3_access_key_id: str = ""
    s3_secret_access_key: str = ""
    s3_region: str = "ap-south-1"
    max_upload_mb: int = 15
    max_request_mb: int = 4  # any other request body (JSON); uploads and sync pushes have their own limits
    sync_max_push_mb: int = 64  # one sync push from a local server (the agent halves its batch on 413)

    # AI assistant + document AI, through LangChain. "none" = deterministic rule-based assistant (no AI model).
    # Otherwise any LangChain provider id: anthropic | openai | google_genai | google_vertexai | azure_openai |
    # bedrock_converse | ollama | groq | mistralai | ... (anthropic, openai and google_genai are installed with [ai]).
    llm_provider: str = "none"
    llm_model: str = ""  # provider's model id; defaults to claude-opus-5-5 for anthropic, required for the others
    # Optional override. Normally each platform's key sits in .env under its usual name (OPENAI_API_KEY,
    # ANTHROPIC_API_KEY, GOOGLE_API_KEY, GROQ_API_KEY, ...): see export_credentials() below.
    llm_api_key: str = ""
    llm_base_url: str = ""  # optional: OpenAI-compatible gateway, Ollama host, proxy...
    llm_max_tokens: int = 16000
    llm_timeout_seconds: float = 120.0
    llm_max_retries: int = 2
    llm_options: dict[str, Any] = Field(default_factory=dict)  # extra chat-model kwargs (JSON), e.g. {"temperature":0}
    anthropic_effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"  # Claude only
    anthropic_fallbacks: bool = True  # Claude only: server-side refusal fallback (beta server-side-fallback-2026-07-01)
    # Cost tracking only (USD per million tokens). Defaults are Claude Opus 5.5 list prices: set them for your model.
    llm_cost_input_per_mtok_usd: float = 4.0
    llm_cost_output_per_mtok_usd: float = 20.0
    llm_cost_cache_read_per_mtok_usd: float = 0.20
    llm_cost_cache_write_per_mtok_usd: float = 5.0  # 1.25x input for the 5-minute cache
    ai_monthly_token_budget: int = 2_000_000  # per organisation
    ai_chat_rate_limit_per_minute: int = 20  # per user

    cloud_sync_url: str = ""
    edge_node_id: str = ""
    edge_node_secret: str = ""
    sync_interval_seconds: int = 15

    # Commercial model. "subscription": SaaS plans managed by the platform admin. "licence": self-hosted installation
    # whose entitlements come from a signed (Ed25519) licence token, verified offline.
    commercial_model: Literal["subscription", "licence"] = "subscription"
    # Businesses with no subscription row: "full" (dev / plans not set up yet) or "restricted" (production SaaS).
    unsubscribed_access: Literal["full", "restricted"] = "full"
    subscription_grace_days: int = 7  # after the paid period ends, before premium features pause
    licence_public_key: str = ""  # base64 raw Ed25519 public key (installations verify tokens with it)
    licence_private_key: str = ""  # base64 raw Ed25519 private key: ONLY on the licensing server
    licence_offline_grace_days: int = 30  # default for newly issued licences
    licensing_server_url: str = ""  # where installations activate/refresh (e.g. https://app.dukaaniq.in)
    licensing_rate_limit_per_hour: int = 30  # per client IP on the public /licensing endpoints

    log_level: str = "INFO"
    metrics_token: str = ""  # if set, GET /metrics requires "Authorization: Bearer <token>" (set it in production)
    worker_metrics_port: int = 0  # Celery worker Prometheus endpoint (0 = off); multiprocess via PROMETHEUS_MULTIPROC_DIR
    log_json: bool = False
    sentry_dsn: str = ""
    otel_exporter_otlp_endpoint: str = ""
    mlflow_tracking_uri: str = ""
    model_artifact_path: str = "./model_artifacts"

    @field_validator("llm_provider")
    @classmethod
    def _provider_id(cls, v: str) -> str:
        return (v or "none").strip().lower()

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def is_production(self) -> bool:
        return self.environment == "production"


# Platform credentials in .env are exported to the process environment, so every LangChain integration finds its
# key under its usual name (OPENAI_API_KEY, ANTHROPIC_API_KEY, GROQ_API_KEY, MISTRAL_API_KEY, AWS_*, ...) exactly as
# if it had been set in the shell. Only credential-shaped names move; nothing else in .env is exported.
_CREDENTIAL_NAME = re.compile(r"^[A-Z][A-Z0-9_]*_(API_KEY|APIKEY|API_TOKEN|AUTH_TOKEN|ACCESS_TOKEN)$")
_CREDENTIAL_EXTRA = frozenset(
    {
        "HF_TOKEN",
        "AZURE_OPENAI_ENDPOINT",
        "OPENAI_API_VERSION",
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_SESSION_TOKEN",
        "AWS_REGION",
        "AWS_DEFAULT_REGION",
        "AWS_BEARER_TOKEN_BEDROCK",
        "GOOGLE_APPLICATION_CREDENTIALS",
        "GOOGLE_CLOUD_PROJECT",
        "GOOGLE_CLOUD_LOCATION",
        "WATSONX_URL",
        "WATSONX_PROJECT_ID",
    }
)


def export_credentials(
    env_files: Iterable[str | Path] = _ENV_FILES, environ: MutableMapping[str, str] | None = None
) -> list[str]:
    """Copy non-empty platform credentials from the .env file(s) into the environment. A variable already set in
    the real environment wins. Returns the exported names (never the values)."""
    from dotenv import dotenv_values

    target = os.environ if environ is None else environ
    found: dict[str, str] = {}
    for f in env_files:  # later files win, as in Settings
        if Path(f).is_file():
            found.update({k: v for k, v in dotenv_values(f).items() if v})
    exported = []
    for name, value in found.items():
        if (name in _CREDENTIAL_EXTRA or _CREDENTIAL_NAME.match(name)) and not target.get(name):
            target[name] = value
            exported.append(name)
    return sorted(exported)


@lru_cache
def get_settings() -> Settings:
    # The test suite (ENVIRONMENT=test in the real environment) reads no .env file: a developer's keys, prices or
    # limits there must not change what the tests see.
    s = Settings(_env_file=None) if os.environ.get("ENVIRONMENT") == "test" else Settings()
    if s.is_production and (s.jwt_secret.startswith("change-me") or len(s.jwt_secret) < 32):
        raise RuntimeError("JWT_SECRET must be set to a strong secret (32+ characters) in production")
    if s.environment != "test":  # the test suite never sees real keys
        export_credentials()
    return s
