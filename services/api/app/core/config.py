"""Environment-driven configuration. Every deployment (dev, edge server, cloud) is configured via env vars."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

_ENV_FILES = (Path(__file__).resolve().parents[4] / ".env", ".env")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=_ENV_FILES, extra="ignore", env_file_encoding="utf-8")

    environment: Literal["development", "test", "production"] = "development"
    deployment_mode: Literal["cloud", "edge"] = "cloud"
    app_name: str = "DukaanIQ"
    api_prefix: str = "/api/v1"

    database_url: str = "postgresql+psycopg://dukaaniq_app:dukaaniq_app_dev@localhost:5433/dukaaniq"
    database_admin_url: str = "postgresql+psycopg://dukaaniq_admin:dukaaniq_admin_dev@localhost:5433/dukaaniq"
    db_pool_size: int = 10
    redis_url: str = "redis://localhost:6380/0"
    celery_always_eager: bool = False  # run background jobs inline (tests / single-process edge installs)
    jobs_inline: bool = False  # API runs forecast jobs synchronously instead of queueing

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

    llm_provider: Literal["none", "anthropic", "openai_compatible"] = "none"
    anthropic_api_key: str = ""
    anthropic_model: str = ""
    openai_compat_base_url: str = ""
    openai_compat_api_key: str = ""
    openai_compat_model: str = ""
    ai_monthly_token_budget: int = 2_000_000

    weather_provider: Literal["none", "openmeteo"] = "none"

    cloud_sync_url: str = ""
    edge_node_id: str = ""
    edge_node_secret: str = ""
    sync_interval_seconds: int = 15

    licence_public_key: str = ""
    licence_private_key: str = ""
    licence_offline_grace_days: int = 30

    log_level: str = "INFO"
    log_json: bool = False
    sentry_dsn: str = ""
    otel_exporter_otlp_endpoint: str = ""
    mlflow_tracking_uri: str = ""
    model_artifact_path: str = "./model_artifacts"

    default_timezone: str = "Asia/Kolkata"
    default_currency: str = "INR"
    extra: dict[str, str] = Field(default_factory=dict)

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def is_production(self) -> bool:
        return self.environment == "production"


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    if s.is_production and s.jwt_secret.startswith("change-me"):
        raise RuntimeError("JWT_SECRET must be set to a strong secret in production")
    return s
