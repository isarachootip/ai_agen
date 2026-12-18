"""Application configuration validated via pydantic-settings."""

from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_DEV_JWT_SECRET = "dev-only-change-me-in-production"


class Settings(BaseSettings):
    """Typed runtime configuration loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: Literal["development", "test", "staging", "production"] = "development"
    log_level: str = "INFO"
    app_version: str = "0.1.0"

    # Database URLs (app_user enforces RLS; migration URL uses table owner)
    database_url: str = "postgresql+asyncpg://app_user:app_dev_password@localhost:5432/chatbot"
    database_migration_url: str = (
        "postgresql+asyncpg://postgres:postgres_dev_password@localhost:5432/chatbot"
    )
    test_database_url: str = (
        "postgresql+asyncpg://app_user:app_dev_password@localhost:5432/chatbot_test"
    )
    test_database_migration_url: str = (
        "postgresql+asyncpg://postgres:postgres_dev_password@localhost:5432/chatbot_test"
    )

    # Redis / ARQ
    redis_url: str = "redis://localhost:6379/0"

    # S3 / MinIO storage
    s3_endpoint_url: str = "http://localhost:9000"
    s3_access_key: str = "minioadmin"
    s3_secret_key: str = "minioadmin_dev_password"
    s3_bucket: str = "knowledge-base"

    # Embeddings (locked at 1024 dimensions across providers)
    embedding_provider: Literal["bge_m3", "openai", "gemini", "mock"] = "gemini"
    embedding_model: str = "gemini-embedding-001"
    embedding_dimensions: int = Field(default=1024, ge=1)
    openai_api_key: str = ""

    # LLM (pluggable: Google Gemini or Anthropic Claude)
    llm_provider: Literal["gemini", "anthropic"] = "gemini"
    gemini_api_key: str = ""
    gemini_use_vertexai: bool = False
    anthropic_api_key: str = ""
    llm_default_model: str = "gemini-3.5-flash-lite"
    llm_escalation_model: str = "gemini-3.8-flash"
    llm_escalation_enabled: bool = False

    # Voice Note (Pluggable STT / TTS: gemini, openai, mock)
    stt_provider: Literal["gemini", "openai", "mock"] = "gemini"
    stt_model: str = "gemini-2.5-flash"
    tts_provider: Literal["gemini", "openai", "mock"] = "gemini"
    tts_model: str = "gemini-2.5-flash-preview-tts"
    voice_max_bytes: int = Field(default=10 * 1024 * 1024, ge=1024)
    voice_max_duration_ms: int = Field(default=120_000, ge=1000)
    voice_media_url_ttl_seconds: int = Field(default=3600, ge=60)

    # Real-time Live Voicebot (Gemini Live API or Mock for offline dev/tests)
    voice_live_provider: Literal["gemini", "mock"] = "gemini"
    voice_live_model: str = "gemini-2.5-flash-native-audio-preview-12-2025"
    voice_live_max_session_seconds: int = Field(default=300, ge=15, le=3600)

    # Security & Auth
    fernet_key: str = ""
    supabase_url: str = ""
    supabase_jwks_url: str = ""
    jwt_secret: str = ""
    jwt_expire_minutes: int = Field(default=60 * 24 * 7, ge=5, le=60 * 24 * 30)
    dev_jwt_secret: str = DEFAULT_DEV_JWT_SECRET
    public_api_base_url: str = "http://localhost:8000"
    api_root_path: str = ""
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"

    # Payments (Omise)
    omise_public_key: str = ""
    omise_secret_key: str = ""
    omise_webhook_secret: str = ""

    # Observability, Rate Limiting & Cost Estimation
    sentry_dsn: str = ""
    sentry_traces_sample_rate: float = Field(default=0.1, ge=0.0, le=1.0)
    rate_limit_tenant_per_minute: int = Field(default=120, ge=1)
    rate_limit_customer_per_minute: int = Field(default=20, ge=1)
    usd_to_thb_rate: float = Field(default=35.0, gt=0.0)

    def effective_jwt_secret(self) -> str:
        """Return active HS256 JWT signing secret, or empty string if unconfigured."""
        if self.jwt_secret.strip():
            return self.jwt_secret.strip()
        dev_secret = self.dev_jwt_secret.strip()
        if dev_secret and dev_secret != DEFAULT_DEV_JWT_SECRET:
            return dev_secret
        if self.app_env in {"development", "test"}:
            return dev_secret
        return ""

    def validate_production_readiness(self) -> None:
        """Fail fast in staging/production when critical security settings are unsafe."""
        if self.app_env not in {"staging", "production"}:
            return
        if not self.fernet_key.strip():
            raise RuntimeError("FERNET_KEY must be set in staging/production")
        if not self.supabase_jwks_url.strip() and not self.effective_jwt_secret():
            raise RuntimeError(
                "JWT_SECRET (or SUPABASE_JWKS_URL) must be configured in staging/production"
            )
        if "*" in [o.strip() for o in self.cors_origins.split(",")]:
            raise RuntimeError("Wildcard CORS_ORIGINS='*' is forbidden with credentials")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
