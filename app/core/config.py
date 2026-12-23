from functools import lru_cache
from typing import Annotated

from fastapi import Depends, Request
from pydantic import Field, PostgresDsn, RedisDsn, SecretStr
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
    # Optional: without it the API works the same, but does not cache.
    redis_url: RedisDsn | None = None
    jwt_secret_key: SecretStr = Field(min_length=32)
    access_token_minutes: int = Field(default=15, gt=0)
    refresh_token_days: int = Field(default=7, gt=0)


@lru_cache
def get_settings() -> Settings:
    """Build the settings once and reuse the same object for the life of the process."""
    return Settings()


def get_app_settings(request: Request) -> Settings:
    """Return the settings this application was created with, which tests can replace."""
    return request.app.state.settings


SettingsDep = Annotated[Settings, Depends(get_app_settings)]
