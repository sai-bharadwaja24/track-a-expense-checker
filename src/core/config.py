"""Application configuration loaded from environment variables."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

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


def load_settings(database_url_override: str | None = None) -> Settings:
    """Build Settings from environment variables with safe local defaults."""
    default_sqlite = f"sqlite:///{(PROJECT_ROOT / 'data' / 'expense_checker.db').as_posix()}"
    db_url = database_url_override or os.getenv("DATABASE_URL") or default_sqlite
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
