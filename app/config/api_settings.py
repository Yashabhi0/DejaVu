"""
Application-layer settings loaded from environment variables.

Single responsibility: declare every config value the app layer needs,
validate it at startup via pydantic-settings, and expose a cached
get_settings() factory for FastAPI dependency injection.

Usage in a route:
    from fastapi import Depends
    from app.config import get_settings, ApiSettings

    @router.get("/example")
    def example(settings: ApiSettings = Depends(get_settings)) -> dict:
        ...

To override in tests:
    app.dependency_overrides[get_settings] = lambda: ApiSettings(
        groq_api_key="test-key", ...
    )
"""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class ApiSettings(BaseSettings):
    """All environment-sourced config values for the application layer."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # LLM provider
    groq_api_key: SecretStr = Field(..., description="Groq API key for chat completions.")

    # Vector store
    redis_url: str = Field(..., description="Redis connection URL, e.g. redis://redis:6379.")

    # Cache tuning
    similarity_threshold_default: float = Field(
        0.92,
        ge=0.0,
        le=1.0,
        description="Cosine-similarity threshold above which a cache hit is declared.",
    )
    near_miss_threshold: float = Field(
        0.70,
        ge=0.0,
        le=1.0,
        description="Lower bound cosine-similarity threshold for near-miss tracking.",
    )
    cache_ttl_default_seconds: int = Field(
        86400,
        gt=0,
        description="Default TTL (seconds) for cached responses.",
    )
    cache_ttl_short_seconds: int = Field(
        3600,
        gt=0,
        description="Short TTL (seconds) for volatile/low-confidence cached responses.",
    )

    # Admin / OAuth
    google_client_id: str = Field(
        default="",
        description="Google OAuth 2.0 client ID for the admin dashboard.",
    )
    google_client_secret: SecretStr = Field(
        default=SecretStr(""),
        description="Google OAuth 2.0 client secret for the admin dashboard.",
    )
    secure_cookie: bool = Field(
        default=False,
        description="Set Secure flag on admin session cookies. Recommended True behind TLS in production.",
    )

    # Dual-index migration
    previous_embedding_model_version: str = Field(
        default="",
        description="Previous embedding model version for dual-index lookup window.",
    )
    previous_cache_index_name: str = Field(
        default="",
        description="Explicit previous Redis vector index name for dual-index lookup.",
    )

    # Session / JWT signing
    session_secret_key: SecretStr = Field(
        default=SecretStr("change-me-in-production"),
        description=(
            "Secret key used to sign admin session JWTs. "
            "Must be a long random string in production. "
            "Set SESSION_SECRET_KEY in .env."
        ),
    )
    session_ttl_seconds: int = Field(
        default=3600,
        gt=0,
        description="Lifetime in seconds for the admin session JWT cookie.",
    )

    # Runtime
    app_env: str = Field(
        default="development",
        description="Deployment environment: development | staging | production.",
    )
    port: int = Field(
        default=8000,
        gt=0,
        lt=65536,
        description="TCP port the Uvicorn server listens on.",
    )

    # Observability / cost tracking
    groq_cost_per_1k_tokens: float = Field(
        default=0.0001,
        ge=0.0,
        description=(
            "Estimated USD cost per 1 000 output tokens from the Groq provider. "
            "Used only for the estimated_cost_savings_total Prometheus counter."
        ),
    )

    # Frontend / CORS
    frontend_origin: str = Field(
        default="http://localhost:5173",
        description=(
            "Origin of the Vite dev server (or deployed frontend) that is "
            "allowed to make cross-origin requests. Set FRONTEND_ORIGIN in .env."
        ),
    )


@lru_cache(maxsize=1)
def get_settings() -> ApiSettings:
    """Return the cached singleton ApiSettings instance."""
    return ApiSettings()
