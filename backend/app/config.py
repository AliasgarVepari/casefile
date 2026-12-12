"""Runtime settings, read from environment variables (and a local .env if present)."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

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
    # Fraud scenarios and look-alikes that start by themselves, on average, per hour. Visitors
    # can also start them from the page.
    scenario_random_per_hour: float = 4.0
    scenario_max_active: int = 4

    # Prices. "auto" uses the live public feed and falls back to simulated prices whenever it
    # is unavailable; "simulated" never contacts it (tests, and the fixed-seed evaluation,
    # which live prices would make unrepeatable).
    price_feed: Literal["auto", "simulated"] = "auto"
    # Followed if open; any that are closed are replaced by the most traded open symbols.
    market_symbols: str = "R_50,R_75,R_100"
    # No message for this long and the live connection is treated as dead.
    feed_stale_after_s: float = 10.0
    # Live prices missing for this long and simulated ones take over until they return.
    feed_fallback_after_s: float = 5.0
    feed_backoff_base_s: float = 1.0
    feed_backoff_cap_s: float = 30.0
    # Seconds between simulated ticks.
    tick_interval_s: float = 1.0
    # How much price history is kept for "what did the market do in this window".
    tick_retention_s: int = 6 * 60 * 60

    @property
    def symbols(self) -> tuple[str, ...]:
        return tuple(s.strip() for s in self.market_symbols.split(",") if s.strip())


@lru_cache
def get_settings() -> Settings:
    return Settings()
