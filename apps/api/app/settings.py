from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "AI Mock Interview Engine"
    environment: str = "development"           # development | production

    # Database: Postgres + pgvector in Docker/production; SQLite works for quick local runs.
    database_url: str = "sqlite+aiosqlite:///./interview.db"

    # Redis enables the background worker (arq). Without it, jobs run in-process.
    redis_url: str | None = None

    # Private file storage. Never mounted as static files.
    storage_dir: Path = Path("./storage")
    max_upload_mb: int = 10

    # Auth
    jwt_secret: str = "change-me-in-.env"
    access_token_minutes: int = 30
    refresh_token_days: int = 14
    cors_origins: str = "http://localhost:3000"

    # Interview defaults
    default_questions: int = 8
    audio_retention_days: int = 30

    # Rate limits (per user, per minute) for endpoints that call models
    llm_rate_per_minute: int = 30
    auth_rate_per_minute: int = 10

    @property
    def cors_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def is_postgres(self) -> bool:
        return self.database_url.startswith("postgresql")


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    if s.database_url.startswith("postgresql://"):
        s.database_url = s.database_url.replace("postgresql://", "postgresql+asyncpg://", 1)
    if s.environment == "production" and (s.jwt_secret == "change-me-in-.env" or len(s.jwt_secret) < 32):
        raise RuntimeError("Set JWT_SECRET to a random string of at least 32 characters before running in production.")
    return s
