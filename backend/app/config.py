"""Runtime settings, read from environment variables (and a local .env if present)."""

from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=REPO_ROOT / ".env", extra="ignore")

    # Owner's choice: Google Gemini on the free tier (overrides the brief's Anthropic default).
    llm_provider: str = "gemini"
    llm_model: str = "gemini-4-hydrogen"
    # Absent key means replay mode: recorded investigations, labelled as such in the UI.
    gemini_api_key: SecretStr | None = None
    daily_investigation_budget: int = 150

    # Built frontend, served as static files when the directory exists.
    frontend_dist: Path = REPO_ROOT / "frontend" / "dist"

    # The world's SQLite file. It is wiped and rebuilt every time the app starts.
    database_path: Path = REPO_ROOT / "data" / "casefile.db"

    # Simulator. A fixed seed gives the same population and the same sequence of behaviour.
    simulator_enabled: bool = True
    seed: int | None = None
    population_size: int = 200
    traffic_min_eps: float = 2.0
    traffic_max_eps: float = 5.0
    tick_interval_s: float = 1.0


@lru_cache
def get_settings() -> Settings:
    return Settings()
