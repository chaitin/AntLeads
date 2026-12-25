"""Application configuration with file-based secret loading."""

import os
from functools import lru_cache
from pathlib import Path

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

MIN_SECRET_LENGTH = 32


def _read_secret_file(path: str, field_name: str) -> str:
    file_path = Path(path)
    if not file_path.is_file():
        raise ValueError(f"{field_name} file is missing or unreadable: {path}")
    try:
        value = file_path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise ValueError(f"{field_name} file is unreadable: {path}") from exc
    if not value:
        raise ValueError(f"{field_name} file is empty: {path}")
    return value


class Settings(BaseSettings):
    """Application settings."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Application
    APP_NAME: str = "uPlay Leads"
    APP_ENV: str = "development"
    DEBUG: bool = False
    PUBLIC_BASE_URL: str = ""

    # CORS
    CORS_ORIGINS: list[str] = ["http://localhost:3000", "http://localhost:5173", "*"]

    # Database
    DATABASE_URL: str = "sqlite+aiosqlite:///./antleads.db"

    # AI Scoring
    AI_SCORING_ENABLED: bool = True
    AI_MODEL_NAME: str = "gpt-4"
    OPENAI_API_KEY: str = ""

    # Task automation
    AUTO_TASK_ENABLED: bool = True
    DEFAULT_FOLLOW_UP_DAYS: int = 3

    # Authentication
    AUTH_ENABLED: bool = True
    SESSION_SECRET_KEY: str = "dev-only-insecure-session-secret-change-me"
    SESSION_SECRET_KEY_FILE: str = ""
    SESSION_SECRET_KEY_PREVIOUS: str = ""
    SESSION_SECRET_KEY_PREVIOUS_FILE: str = ""
    SESSION_SECRET_KEY_PREVIOUS_EXPIRES_AT: str = ""
    SESSION_COOKIE_NAME: str = "antleads_session"
    SESSION_COOKIE_SECURE: bool = True
    SESSION_MAX_AGE: int = 60 * 60 * 24 * 7  # 7 days

    # MCP/API key authentication for non-admin API access
    MCP_API_KEY: str = ""
    MCP_API_KEY_FILE: str = ""

    @property
    def is_production(self) -> bool:
        return self.APP_ENV.strip().lower() in {"production", "prod"}

    def _resolve_secret(
        self,
        name: str,
        file_path: str,
        value: str,
        supplied_directly: bool,
        required_in_prod: bool = True,
    ) -> str:
        production = self.is_production
        if production and supplied_directly:
            raise ValueError(
                f"{name} must be provided through {name}_FILE in production; direct values are not accepted"
            )
        if production and required_in_prod and not file_path:
            raise ValueError(f"{name}_FILE is required in production")
        if file_path:
            resolved = _read_secret_file(file_path, name)
        else:
            resolved = value.strip()
        if production and required_in_prod:
            if not resolved:
                raise ValueError(f"{name} is required in production via {name}_FILE")
            if len(resolved) < MIN_SECRET_LENGTH:
                raise ValueError(f"{name} must be at least {MIN_SECRET_LENGTH} characters")
        return resolved

    def _file_path(self, name: str) -> str:
        value = getattr(self, f"{name}_FILE") or os.environ.get(f"{name}_FILE", "")
        return value.strip() if isinstance(value, str) else ""

    def _provided_directly(self, name: str, explicit_fields: set[str]) -> bool:
        return name in explicit_fields or bool(os.environ.get(name))

    @model_validator(mode="after")
    def load_file_secrets(self):
        explicit_fields = set(self.model_fields_set)
        self.SESSION_SECRET_KEY = self._resolve_secret(
            "SESSION_SECRET_KEY",
            self._file_path("SESSION_SECRET_KEY"),
            self.SESSION_SECRET_KEY,
            self._provided_directly("SESSION_SECRET_KEY", explicit_fields),
        )
        previous_file = self._file_path("SESSION_SECRET_KEY_PREVIOUS")
        previous_direct = self._provided_directly("SESSION_SECRET_KEY_PREVIOUS", explicit_fields)
        if previous_file or previous_direct or self.SESSION_SECRET_KEY_PREVIOUS:
            self.SESSION_SECRET_KEY_PREVIOUS = self._resolve_secret(
                "SESSION_SECRET_KEY_PREVIOUS",
                previous_file,
                self.SESSION_SECRET_KEY_PREVIOUS,
                previous_direct,
                required_in_prod=False,
            )
        self.MCP_API_KEY = self._resolve_secret(
            "MCP_API_KEY",
            self._file_path("MCP_API_KEY"),
            self.MCP_API_KEY,
            self._provided_directly("MCP_API_KEY", explicit_fields),
        )
        return self


@lru_cache
def get_settings() -> Settings:
    """Get cached settings instance."""
    return Settings()


settings = get_settings()
