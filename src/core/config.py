"""Application configuration loaded from environment variables."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError

PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(PROJECT_ROOT / ".env", override=False)


def get_git_sha() -> str:
    """Return the current short Git commit SHA, or 'unknown' if unavailable."""
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=PROJECT_ROOT,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        return out.strip() or "unknown"
    except Exception:
        return os.getenv("GIT_SHA", "unknown")


@dataclass(frozen=True)
class Settings:
    """Immutable runtime settings derived from environment variables."""

    app_env: str
    log_level: str
    database_url: str
    llm_provider: str
    gemini_api_key: str
    gemini_model: str
    model_version: str
    git_sha: str


def build_postgres_url(
    user: str,
    password: str,
    host: str,
    port: int | str,
    database: str,
) -> str:
    """Construct a PostgreSQL SQLAlchemy URL with safe percent-encoding for credentials."""
    user_clean = str(user or "").strip()
    host_clean = str(host or "").strip()
    db_clean = str(database or "").strip()
    if not user_clean:
        raise ValueError("POSTGRES_USER must be non-empty when using PostgreSQL.")
    if password is None or str(password) == "":
        raise ValueError("POSTGRES_PASSWORD must be non-empty when using PostgreSQL.")
    if not host_clean:
        raise ValueError("POSTGRES_HOST must be non-empty when using PostgreSQL.")
    if not db_clean:
        raise ValueError("POSTGRES_DB must be non-empty when using PostgreSQL.")
    try:
        port_int = int(port)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"POSTGRES_PORT must be a valid integer (got {port!r}).") from exc
    if not (1 <= port_int <= 65535):
        raise ValueError(f"POSTGRES_PORT must be between 1 and 65535 (got {port_int}).")

    url = URL.create(
        drivername="postgresql+psycopg",
        username=user_clean,
        password=str(password),
        host=host_clean,
        port=port_int,
        database=db_clean,
    )
    return url.render_as_string(hide_password=False)


def validate_database_url(database_url: str) -> str:
    """Validate SQLAlchemy database URL structure and catch unescaped credential issues."""
    raw = str(database_url or "").strip()
    if not raw:
        raise ValueError("DATABASE_URL must be non-empty.")
    try:
        parsed = make_url(raw)
    except (ArgumentError, ValueError) as exc:
        raise ValueError(
            "Invalid DATABASE_URL. If PostgreSQL credentials contain URL-reserved characters "
            "(@, :, /, ?, #, %), set DB_BACKEND=postgresql with POSTGRES_USER/POSTGRES_PASSWORD/"
            "POSTGRES_HOST/POSTGRES_PORT/POSTGRES_DB instead of manual URI interpolation."
        ) from exc

    if not parsed.drivername.startswith("sqlite"):
        host = parsed.host or ""
        if not host or any(ch in host for ch in ("@", "/", "?", "#", " ")):
            raise ValueError(
                "Invalid database host in DATABASE_URL (check for unescaped '@' or reserved "
                "characters in credentials)."
            )
        if not parsed.database:
            raise ValueError("Database name must be present in DATABASE_URL.")
        if parsed.port is not None and not (1 <= int(parsed.port) <= 65535):
            raise ValueError(f"Invalid port in DATABASE_URL: {parsed.port}")
    return raw


def load_settings(database_url_override: str | None = None) -> Settings:
    """Build Settings from environment variables with safe local defaults."""
    default_sqlite = f"sqlite:///{(PROJECT_ROOT / 'data' / 'expense_checker.db').as_posix()}"
    env_db_url = os.getenv("DATABASE_URL")
    db_backend = os.getenv("DB_BACKEND", "").strip().lower()
    if database_url_override:
        db_url = validate_database_url(database_url_override)
    elif db_backend in {"postgres", "postgresql"}:
        db_url = build_postgres_url(
            user=os.getenv("POSTGRES_USER", ""),
            password=os.getenv("POSTGRES_PASSWORD", ""),
            host=os.getenv("POSTGRES_HOST", "postgres"),
            port=os.getenv("POSTGRES_PORT", "5432"),
            database=os.getenv("POSTGRES_DB", ""),
        )
    elif env_db_url:
        db_url = validate_database_url(env_db_url)
    else:
        db_url = default_sqlite
    return Settings(
        app_env=os.getenv("APP_ENV", "development"),
        log_level=os.getenv("LOG_LEVEL", "INFO"),
        database_url=db_url,
        llm_provider=os.getenv("LLM_PROVIDER", "gemini"),
        gemini_api_key=os.getenv("GEMINI_API_KEY", ""),
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-2.5-flash"),
        model_version=os.getenv("MODEL_VERSION", "hybrid-rag-sql-v1.0"),
        git_sha=get_git_sha(),
    )
