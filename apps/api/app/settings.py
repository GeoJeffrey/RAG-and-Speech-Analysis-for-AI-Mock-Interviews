from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv
from pydantic_settings import BaseSettings, SettingsConfigDict

# Load .env into the process environment (not only into Settings), so the model
# layer in core/ also sees API keys and LLM_* overrides. Real environment
# variables win over .env; apps/api/.env wins over the repo-root .env.
_REPO_ROOT = Path(__file__).resolve().parents[3]
load_dotenv(Path.cwd() / ".env")
load_dotenv(_REPO_ROOT / "apps" / "api" / ".env")
load_dotenv(_REPO_ROOT / ".env")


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
    # Public demo (docs/DEPLOY.md, apps/api/seed_demo.py): the shared account, which cannot be deleted.
    demo_email: str = ""
    demo_password: str = "demo-interview"
    # Google sign-in (docs/GOOGLE_SIGNIN.md): the OAuth client id of a "Web application" client.
    # Empty: the Google button is hidden and POST /auth/google answers 404.
    google_client_id: str = ""

    # Interview defaults
    default_questions: int = 8
    # Research study: when on, participants must accept the current consent text
    # (data/consent.md) before their first interview.
    study_mode: bool = False
    consent_version: str = "study-v1"
    # Experiment switches crossed in the study; each participant gets one combination
    # (app/services/study.py). Any of: question_source, retrieval_mode, judge_mode, policy.
    study_factors: str = "question_source,retrieval_mode"
    audio_retention_days: int = 30

    # Coding round (core/coding, docs/CODING_ROUND.md): off by default. CODING_SANDBOX=auto|docker|subprocess
    # is read by core/coding/sandbox.py.
    coding_round: bool = True    # global kill switch (CODING_ROUND=0): hides the coding question and the practice page
    coding_runs_per_minute: int = 20
    # Time for the coding question inside an interview, by difficulty. CODING_TIME_LIMIT_S (seconds, 0 = off)
    # overrides all three, for trying the flow with a short limit.
    coding_minutes_easy: int = 15
    coding_minutes_medium: int = 20
    coding_minutes_hard: int = 25
    coding_time_limit_s: int = 0
    coding_silence_s: int = 180   # quiet this long (no typing, running or talking): one gentle prompt

    # Voice emotion estimate (core/speech/emotion.py, docs/VOICE_EMOTION.md): off by default. An experimental
    # signal on the report, never a score. EMOTION_MODEL_DIR and EMOTION_THREADS are read by core/speech/emotion.py.
    voice_emotion: bool = False

    # Whole-API token-bucket rate limiting (services/ratelimit.py, docs/SCALING.md): off by default.
    # Buckets live in Redis when REDIS_URL is set, else in memory. Every request takes one token per
    # client IP and one per signed-in user; the burst is the bucket size.
    rate_limit_redis: bool = False
    rate_limit_user_per_minute: float = 120
    rate_limit_user_burst: int = 40
    rate_limit_ip_per_minute: float = 300
    rate_limit_ip_burst: int = 100
    # Prometheus metrics at GET /metrics (services/metrics.py): off by default.
    metrics_enabled: bool = False

    # Rate limits (per user, per minute) for endpoints that call models
    llm_rate_per_minute: int = 30
    # How many answers one process scores at the same time. 1 on a laptop: two judge calls at once, next to the chat
    # model, crashed the local model server (HTTP 500) and cost answers their score.
    judge_concurrency: int = 1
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
    if s.database_url.startswith("postgres://"):    # the short form some hosts give
        s.database_url = "postgresql://" + s.database_url[len("postgres://"):]
    if s.database_url.startswith("postgresql://"):
        s.database_url = s.database_url.replace("postgresql://", "postgresql+asyncpg://", 1)
    if s.environment == "production" and (s.jwt_secret == "change-me-in-.env" or len(s.jwt_secret) < 32):
        raise RuntimeError("Set JWT_SECRET to a random string of at least 32 characters before running in production.")
    return s
