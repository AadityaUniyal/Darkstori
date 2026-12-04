"""Consolidated Backend Configuration Management.

This is the single source of truth for all configuration.
Uses Pydantic BaseSettings for validation and type safety.
"""

from pathlib import Path
from typing import List, Union, Any

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings

# Project paths
PROJECT_ROOT = Path(__file__).parent.parent.parent
DATA_DIR = PROJECT_ROOT / "data"
RAW_DATA_DIR = DATA_DIR / "raw"
PROCESSED_DATA_DIR = DATA_DIR / "processed"
EXTERNAL_DATA_DIR = DATA_DIR / "external"
MODELS_DIR = PROJECT_ROOT / "models"

# Create directories if they don't exist
for directory in [RAW_DATA_DIR, PROCESSED_DATA_DIR, EXTERNAL_DATA_DIR, MODELS_DIR]:
    try:
        directory.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass


class Settings(BaseSettings):
    """Application settings with validation."""

    # Environment
    ENVIRONMENT: str = "development"

    # API Settings
    APP_NAME: str = "Darkstor — Hyperlocal Delivery Intelligence"
    VERSION: str = "3.0.0"
    DEBUG: bool = False
    HOST: str = "0.0.0.0"
    PORT: int = 8000

    # Optional rollout filter. Location search and the basemap are not limited
    # to a static city list; configured operating markets come from the database.
    FOCUS_CITIES: List[str] = []

    # Replace public OpenStreetMap endpoints with managed/self-hosted services
    # before scaling location search or POI analysis.
    GEOCODER_BASE_URL: str = "https://nominatim.openstreetmap.org"
    OVERPASS_API_URL: str = "https://overpass-api.de/api/interpreter"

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
    SEED_DEMO_DATA: bool = False
    # Used only by an explicitly configured upstream webhook integration.
    # It intentionally has no development default.
    INBOUND_WEBHOOK_SECRET: str = ""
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
        "https://darkstor.vercel.app",
        "https://darkstore-intelligence.vercel.app",
        "http://localhost:3000",
        "http://localhost:8501",
        "http://localhost:5173",
        "http://127.0.0.1:3000",
        "http://127.0.0.1:5173",
    ]

    # External APIs
    GOOGLE_MAPS_API_KEY: str = ""
    GOOGLE_PLACES_API_KEY: str = ""
    GOOGLE_GEOCODING_API_KEY: str = ""
    GOOGLE_DISTANCE_MATRIX_API_KEY: str = ""
    GOOGLE_API_DAILY_LIMIT: int = 40000

    # Rate Limiting
    RATE_LIMIT_PER_MINUTE: int = 60

    # Cache
    CACHE_TTL_SECONDS: int = 300  # 5 minutes
    REDIS_URL: str = "redis://localhost:6379/0"

    # Celery Configuration
    CELERY_BROKER_URL: str = "redis://localhost:6379/1"
    CELERY_RESULT_BACKEND: str = "redis://localhost:6379/2"

    # Monitoring
    ENABLE_METRICS: bool = True
    LOG_LEVEL: str = "INFO"

    # Email Configuration
    SMTP_HOST: str = "smtp.gmail.com"
    SMTP_PORT: int = 587
    SMTP_USER: str = ""
    SMTP_PASSWORD: str = ""
    ALERT_EMAIL: str = ""

    # Scraping Configuration
    SCRAPE_DELAY_SECONDS: int = 2
    MAX_RETRIES: int = 3

    # MLflow Configuration
    MLFLOW_TRACKING_URI: str = "http://localhost:5000"
    MLFLOW_ARTIFACT_LOCATION: str = "./mlruns"
    MLFLOW_SERVER_HOST: str = "0.0.0.0"
    MLFLOW_SERVER_PORT: int = 5000
    MLFLOW_SERVER_WORKERS: int = 1
    MLFLOW_ENABLE_TRACKING: bool = True
    MLFLOW_START_SERVER_SUBPROCESS: bool = False

    # Model Serving Configuration
    MODEL_CACHE_TTL_SECONDS: int = 3600
    MODEL_RELOAD_CHECK_INTERVAL: int = 60
    DEFAULT_MODEL_NAME: str = "demand_forecasting_model"

    # ML Monitoring Configuration
    ENABLE_PERFORMANCE_MONITORING: bool = True
    ENABLE_DRIFT_DETECTION: bool = True
    DRIFT_CHECK_FREQUENCY_DAYS: int = 7
    PERFORMANCE_ROLLING_WINDOWS: List[int] = [7, 30, 90]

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
            return "sqlite+aiosqlite:///darkstor.db"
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
        if len(self.INBOUND_WEBHOOK_SECRET) < 32:
            raise ValueError("INBOUND_WEBHOOK_SECRET must be at least 32 characters in production")
        # In production, sanitize origins by removing wildcard and loopback entries
        if isinstance(self.ALLOWED_ORIGINS, list):
            self.ALLOWED_ORIGINS = [
                origin for origin in self.ALLOWED_ORIGINS
                if origin != "*" and "localhost" not in origin and "127.0.0.1" not in origin
            ]
            if not self.ALLOWED_ORIGINS:
                self.ALLOWED_ORIGINS = [
                    "https://darkstor.vercel.app",
                    "https://darkstore-intelligence.vercel.app",
                ]
        elif isinstance(self.ALLOWED_ORIGINS, str):
            origins = [
                o.strip() for o in self.ALLOWED_ORIGINS.split(",")
                if o.strip() and o.strip() != "*" and "localhost" not in o and "127.0.0.1" not in o
            ]
            self.ALLOWED_ORIGINS = origins or [
                "https://darkstor.vercel.app",
                "https://darkstore-intelligence.vercel.app",
            ]
        return self

    @field_validator("PERFORMANCE_ROLLING_WINDOWS", mode="before")
    @classmethod
    def validate_int_list_from_env(cls, v):
        """Allow comma-separated int list values in environment variables."""
        if isinstance(v, str):
            return [int(x.strip()) for x in v.split(",") if x.strip()]
        return v

    model_config = {
        "env_file": [str(PROJECT_ROOT / ".env"), ".env"],
        "case_sensitive": True,
        "extra": "ignore",
        "populate_by_name": True,
    }


settings = Settings()


# Platform Configuration
PLATFORMS = {
    "blinkit": {
        "name": "Blinkit",
        "url": "https://blinkit.com",
        "app_id": "com.grofers.customerapp",
        "color": "red",
    },
    "zepto": {
        "name": "Zepto",
        "url": "https://www.zeptonow.com",
        "app_id": "com.zepto.app",
        "color": "blue",
    },
    "instamart": {
        "name": "Instamart",
        "url": "https://www.swiggy.com/instamart",
        "app_id": "in.swiggy.android",
        "color": "orange",
    },
    "flipkart_minutes": {
        "name": "Flipkart Minutes",
        "url": "https://www.flipkart.com",
        "app_id": "com.flipkart.android",
        "color": "yellow",
    },
}

# City Tier Classification
METRO_CITIES = [
    "Mumbai",
    "Delhi",
    "Bangalore",
    "Hyderabad",
    "Chennai",
    "Kolkata",
    "Pune",
    "Ahmedabad",
]
TIER1_CITIES = [
    "Jaipur",
    "Lucknow",
    "Kanpur",
    "Nagpur",
    "Indore",
    "Thane",
    "Bhopal",
    "Visakhapatnam",
    "Patna",
    "Vadodara",
]
TIER2_CITIES = [
    "Agra",
    "Nashik",
    "Faridabad",
    "Meerut",
    "Rajkot",
    "Varanasi",
    "Srinagar",
    "Amritsar",
    "Allahabad",
    "Ranchi",
]


def get_city_tier(city: str) -> str:
    """Determine city tier based on city name."""
    if city in METRO_CITIES:
        return "Metro"
    elif city in TIER1_CITIES:
        return "Tier1"
    elif city in TIER2_CITIES:
        return "Tier2"
    else:
        return "Tier3"
