"""Runtime settings, read from environment variables (and a local .env if present)."""

from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=REPO_ROOT / ".env", extra="ignore")

    llm_provider: str = "anthropic"
    llm_model: str = "claude-opus-5-5"
    # Absent key means replay mode: recorded investigations, labelled as such in the UI.
    anthropic_api_key: SecretStr | None = None
    daily_investigation_budget: int = 150

    # Built frontend, served as static files when the directory exists.
    frontend_dist: Path = REPO_ROOT / "frontend" / "dist"


@lru_cache
def get_settings() -> Settings:
    return Settings()
