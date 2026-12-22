from functools import lru_cache

from pydantic import PostgresDsn
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings, read from environment variables and then from .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        # .env also holds the POSTGRES_* values used by Docker Compose.
        extra="ignore",
        # Validation errors would otherwise print the database password.
        hide_input_in_errors=True,
    )

    app_name: str = "Team Task Management API"
    database_url: PostgresDsn


@lru_cache
def get_settings() -> Settings:
    """Build the settings once and reuse the same object for the life of the process."""
    return Settings()
