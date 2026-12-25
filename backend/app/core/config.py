import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parents[2]
load_dotenv(BACKEND_DIR / ".env")


@dataclass(frozen=True)
class Settings:
    app_name: str = os.getenv("APP_NAME", "wandera-api")
    api_v1_prefix: str = os.getenv("API_V1_PREFIX", "/api/v1")
    database_url: str = os.getenv("DATABASE_URL", "")
    jwt_secret_key: str = os.getenv("JWT_SECRET_KEY", "")
    jwt_algorithm: str = "HS256"
    jwt_access_token_expire_minutes: int = int(
        os.getenv("JWT_ACCESS_TOKEN_EXPIRE_MINUTES", "30")
    )
    redis_url: str = os.getenv("REDIS_URL", "redis://localhost:6380/0")
    groq_api_key: str = os.getenv("GROQ_API_KEY", "")
    groq_model: str = os.getenv("GROQ_MODEL", "")
    groq_timeout_seconds: float = float(os.getenv("GROQ_TIMEOUT_SECONDS", "30"))
    nominatim_base_url: str = os.getenv(
        "NOMINATIM_BASE_URL",
        "https://nominatim.openstreetmap.org",
    )
    nominatim_user_agent: str = os.getenv(
        "NOMINATIM_USER_AGENT",
        "Wandera/0.1 (contact: admin@wandera.local)",
    )
    nominatim_timeout_seconds: float = float(
        os.getenv("NOMINATIM_TIMEOUT_SECONDS", "10")
    )
    nominatim_min_interval_seconds: float = float(
        os.getenv("NOMINATIM_MIN_INTERVAL_SECONDS", "1.1")
    )
    resolution_min_confidence: float = float(
        os.getenv("RESOLUTION_MIN_CONFIDENCE", "0.80")
    )
    resolution_min_margin: float = float(
        os.getenv("RESOLUTION_MIN_MARGIN", "0.10")
    )


settings = Settings()
