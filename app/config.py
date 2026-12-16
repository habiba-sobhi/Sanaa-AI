"""Application Configuration Module.

Loads and validates environment variables using Pydantic Settings.
"""

from functools import lru_cache
from typing import Literal, Optional
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application runtime settings."""

    # App meta
    APP_NAME: str = "Herfawy AI Service"
    APP_ENV: Literal["development", "production", "testing"] = "development"
    DEBUG: bool = True
    PORT: int = 8000

    # LLM Settings
    LLM_PROVIDER: str = "gemini"
    GEMINI_API_KEY: str = ""
    GEMINI_MODEL: str = "gemini-flash-lite-latest"
    GEMINI_FALLBACK_MODEL: str = "gemini-3.1-flash-lite"
    GEMINI_TIMEOUT_MS: int = 12000
    GEMINI_RETRY_ATTEMPTS: int = 2
    GEMINI_MAX_OUTPUT_TOKENS: int = 1200

    # Chat & Safety
    MAX_HISTORY_TURNS: int = 10
    SAFETY_STRICT_MODE: bool = True

    # Admin authentication for protected knowledge-base endpoints.
    # Leave unset (or empty) to disable admin-protected operations entirely.
    # Never hardcode this value — configure it in .env on each deployment.
    ADMIN_TOKEN: Optional[str] = None

    # Demonstration & Role Security
    # DEMO_MODE: When True, allows role switching from client payload for local development
    # and graduation demonstrations. When False (production), client-supplied roles are rejected
    # unless validated through a trusted backend service-to-service credential.
    DEMO_MODE: bool = True
    BACKEND_SERVICE_KEY: Optional[str] = None

    # Optional Remote Colab VoiceTut-TTS (Abdullah) for Egyptian Arabic
    COLAB_TTS_URL: Optional[str] = None
    COLAB_TTS_TOKEN: Optional[str] = None
    COLAB_TTS_TIMEOUT_SECONDS: float = 15.0

    # Emergency Contacts Configuration
    DEFAULT_REGION: str = "EG"
    # Verified official emergency contact hotlines by region
    VERIFIED_EMERGENCY_NUMBERS: dict = {
        "EG": {
            "GAS": "129",               # طوارئ الغاز الطبيعي
            "ELECTRICITY": "121",       # طوارئ الكهرباء
            "FIRE": "180",              # المطافئ والدفاع المدني
            "AMBULANCE": "123",         # هيئة الإسعاف المصرية
        },
        "INTERNATIONAL": {
            "GAS": "local gas authority",
            "ELECTRICITY": "local electric utility emergency",
            "FIRE": "local fire department",
            "AMBULANCE": "local medical emergency",
        },
    }

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    """Return cached settings instance to avoid re-reading disk on every request."""
    return Settings()
