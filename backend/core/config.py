"""Consolidated Backend Configuration Management.

This is the single source of truth for all configuration.
Uses Pydantic BaseSettings for validation and type safety.
"""

from pathlib import Path
from typing import List, Union

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings

PROJECT_ROOT = Path(__file__).parent.parent.parent


class Settings(BaseSettings):
    """Application settings with validation."""

    # Environment
    ENVIRONMENT: str = "development"

    # API Settings
    APP_NAME: str = "Darkstori — Expiry Markdown Decisions"
    DEBUG: bool = False
    HOST: str = "0.0.0.0"
    PORT: int = 8000

    # Optional list of operating cities, reported by the health endpoint.
    FOCUS_CITIES: List[str] = []

    # Database — must be set via environment variable
    DATABASE_URL: str = ""

    # Database Connection Pool Settings
    DB_POOL_SIZE: int = 10
    DB_MAX_OVERFLOW: int = 20
    DB_POOL_RECYCLE: int = 1800
    DB_POOL_TIMEOUT: int = 30

    # JWT Security
    JWT_SECRET_KEY: str = ""
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    ENCRYPTION_KEY: str = ""
    # Development only: seed the decision-loop sandbox into an empty database.
    SEED_DEMO_DATA: bool = False
    # Public deployments: one shared, clearly labelled sandbox workspace that
    # anyone can enter from the sign-in page. It signs in a single fixed
    # store-manager persona (no other demo roles or emails) and the sample
    # stores are rebuilt when their data is more than a day old.
    PUBLIC_SANDBOX: bool = False
    # Inbound webhooks are signed with each organization's own secret
    # (backend/services/inbound_webhook.py). The platform-wide secret and the
    # old body-only signature are accepted only when the legacy flag is on.
    INBOUND_WEBHOOK_SECRET: str = ""
    ALLOW_LEGACY_INBOUND_SIGNATURE: bool = False
    # Outbound catalog price events (transactional outbox). Delivery is off
    # until both are set; events stay "pending" and visible until then.
    CATALOG_WEBHOOK_URL: str = ""
    CATALOG_WEBHOOK_SECRET: str = ""
    # Sandbox identities are opt-in and are never enabled by default.  Keeping
    # this false avoids manufacturing accounts and operational context in a
    # deployed environment.
    ALLOW_DEMO_LOGIN: bool = False

    # CORS (override via env var as JSON array or comma-separated)
    ALLOWED_ORIGINS: Union[List[str], str] = [
        "https://darkstori.vercel.app",
        "http://localhost:3000",
        "http://localhost:8501",
        "http://localhost:5173",
        "http://127.0.0.1:3000",
        "http://127.0.0.1:5173",
    ]

    # Rate Limiting
    RATE_LIMIT_PER_MINUTE: int = 60

    # Cache, idempotency keys and rate limiting
    REDIS_URL: str = "redis://localhost:6379/0"

    # Logging
    LOG_LEVEL: str = "INFO"

    @field_validator("JWT_SECRET_KEY")
    @classmethod
    def validate_secret_key(cls, v, info):
        """Validate JWT secret key meets minimum security requirements."""
        if not v:
            raise ValueError("JWT_SECRET_KEY must be configured")
        if len(v) < 32:
            raise ValueError("JWT_SECRET_KEY must be at least 32 characters")
        env = info.data.get("ENVIRONMENT", "development")
        if env == "production" and "change" in v.lower() and "production" in v.lower():
            raise ValueError("JWT_SECRET_KEY must be changed in production")
        return v

    @field_validator("DEBUG")
    @classmethod
    def validate_debug(cls, v, info):
        """Ensure DEBUG is False in production."""
        env = info.data.get("ENVIRONMENT", "development")
        if env == "production" and v:
            raise ValueError("DEBUG must be False in production")
        return v

    @field_validator("DATABASE_URL")
    @classmethod
    def validate_database_url(cls, v, info):
        """Ensure DATABASE_URL is set in non-test environments or defaults to local SQLite."""
        env = info.data.get("ENVIRONMENT", "development")
        if not v:
            if env == "production":
                raise ValueError("DATABASE_URL must be set in production via environment or .env file")
            if env == "testing":
                return "sqlite+aiosqlite:///:memory:"
            # Default development SQLite
            return "sqlite+aiosqlite:///darkstori.db"
        return v

    @field_validator("ALLOWED_ORIGINS", "FOCUS_CITIES", mode="before")
    @classmethod
    def validate_list_from_env(cls, v):
        """Allow comma-separated list values in environment variables."""
        if isinstance(v, str):
            return [x.strip() for x in v.split(",") if x.strip()]
        return v

    @model_validator(mode="after")
    def validate_production_configuration(self):
        if self.ENVIRONMENT.lower() != "production":
            return self
        if not self.ENCRYPTION_KEY:
            raise ValueError("ENCRYPTION_KEY must be configured in production")
        if self.ALLOW_LEGACY_INBOUND_SIGNATURE and len(self.INBOUND_WEBHOOK_SECRET) < 32:
            raise ValueError("ALLOW_LEGACY_INBOUND_SIGNATURE needs an INBOUND_WEBHOOK_SECRET of at least 32 characters")
        # In production, sanitize origins by removing wildcard and loopback entries
        if isinstance(self.ALLOWED_ORIGINS, list):
            self.ALLOWED_ORIGINS = [
                origin for origin in self.ALLOWED_ORIGINS
                if origin != "*" and "localhost" not in origin and "127.0.0.1" not in origin
            ]
            if not self.ALLOWED_ORIGINS:
                self.ALLOWED_ORIGINS = [
                    "https://darkstori.vercel.app",
                ]
        elif isinstance(self.ALLOWED_ORIGINS, str):
            origins = [
                o.strip() for o in self.ALLOWED_ORIGINS.split(",")
                if o.strip() and o.strip() != "*" and "localhost" not in o and "127.0.0.1" not in o
            ]
            self.ALLOWED_ORIGINS = origins or [
                "https://darkstori.vercel.app",
            ]
        return self

    model_config = {
        "env_file": [str(PROJECT_ROOT / ".env"), ".env"],
        "case_sensitive": True,
        "extra": "ignore",
        "populate_by_name": True,
    }


settings = Settings()
