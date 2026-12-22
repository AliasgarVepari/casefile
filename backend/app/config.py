"""Runtime settings, read from environment variables (and a local .env if present)."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND = REPO_ROOT / "backend"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=REPO_ROOT / ".env", extra="ignore")

    # Owner's choice: Google Gemini, paid tier since 12 Dec 2026 (overrides the brief's
    # Anthropic default).
    llm_provider: str = "gemini"
    llm_model: str = "gemini-4-hydrogen"
    # Without a key no investigation runs: cases wait in the queue and the page says the agent
    # is off. (From M8, recorded runs fill in, labelled as such.)
    gemini_api_key: SecretStr | None = None
    # Live investigations a day (owner's choice, 12 Dec 2026: 50, about $3.50; the brief said
    # 150). After that, replay mode: scenarios and investigations from recordings.
    daily_investigation_budget: int = 50
    # Replay mode: recorded scenarios with their recorded investigations, used when no live
    # investigation is possible (no key, budget spent, provider refusing).
    replay_enabled: bool = True
    # Where the two halves of each recording live (`make record` writes them).
    recorded_scenarios_dir: Path = BACKEND / "app" / "simulator" / "scenarios" / "recorded"
    recorded_investigations_dir: Path = BACKEND / "app" / "agent" / "recordings"
    # After the provider refuses (HTTP 429), no live investigations for this long.
    live_pause_after_refusal_s: float = 600.0
    # Low flags are investigated live without a visitor asking only while more than this share
    # of the day's budget is left (1 turns that off).
    spare_budget_share: float = 0.5
    # Visitors' own keys (owner's choice, 13 Dec 2026): a visitor can lend the site their model
    # key; while their page is connected the site investigates live with it. Each key pays for
    # at most this many investigations before it is dropped, the site holds at most
    # `visitor_keys_max` at once, and one address can try a key only every
    # `key_attempt_interval_s` seconds (each try asks the provider whether the key is good).
    visitor_keys_enabled: bool = True
    visitor_key_investigations: int = 50
    visitor_keys_max: int = 20
    key_attempt_interval_s: float = 3.0
    # Proxies in front of the app that append to X-Forwarded-For (3 on Render). 0: use the
    # connection's own address. Too high a number lets visitors choose their own address.
    trusted_proxies: int = 0
    # World reset (M8): a new world every this many seconds, or once the database passes this
    # many MB, checked every `world_reset_check_s`. 0 turns either limit off.
    world_reset_every_s: float = 6 * 3600.0
    world_reset_db_mb: float = 200.0
    world_reset_check_s: float = 30.0
    # Our own cap, kept under the project's per-minute request limit (shown in AI Studio).
    llm_requests_per_minute: int = 10
    # The turn that writes the case file is the slow one: 14 to 22 s in the first live runs.
    llm_request_timeout_s: float = 60.0
    # For the scorecard's cost per case: gemini-4-hydrogen's paid-tier prices, thought tokens
    # billed as output (https://ai.google.dev/gemini-api/docs/pricing, read 12 Dec 2026).
    # Set both to 0 when running on the free tier.
    llm_usd_per_million_input_tokens: float = 1.50
    llm_usd_per_million_output_tokens: float = 7.50
    # The other providers a visitor's key may be for (owner's request, 14 Dec 2026); the
    # site's own key stays Gemini. Each has the model its keys are used with and that model's
    # list prices, read on 14 Dec 2026 from the provider's own pricing page, with reasoning
    # billed as output. DeepSeek's are its peak-hours prices (off-peak is half). None of these
    # has been run with a real key here, so no cost per investigation is known for them.
    openai_model: str = "gpt-6.2-sol"
    openai_usd_per_million_input_tokens: float = 2.00
    openai_usd_per_million_output_tokens: float = 10.00
    anthropic_model: str = "claude-opus-5-5"
    anthropic_usd_per_million_input_tokens: float = 4.00
    anthropic_usd_per_million_output_tokens: float = 20.00
    deepseek_model: str = "deepseek-flash"
    deepseek_usd_per_million_input_tokens: float = 0.30
    deepseek_usd_per_million_output_tokens: float = 1.20

    # Browsers watching the live stream at once. More are turned away with a 503.
    stream_max_clients: int = 100
    # Scenario injections: one per visitor (IP address) every this many seconds, and at most
    # this many a minute overall. 0 turns either limit off.
    inject_interval_per_ip_s: float = 20.0
    inject_per_minute: int = 6

    # Investigations (brief, section 8): limits per investigation, and how many run at once.
    # The brief's 60 s was raised to 120 s by the owner (12 Dec 2026) after live runs timed out.
    agent_max_tool_calls: int = 12
    agent_timeout_s: float = 120.0
    agent_concurrency: int = 2

    # Built frontend, served as static files when the directory exists.
    frontend_dist: Path = REPO_ROOT / "frontend" / "dist"

    # The world's SQLite file. It is wiped and rebuilt every time the app starts.
    database_path: Path = REPO_ROOT / "data" / "casefile.db"

    # Memory of past cases (docs/design.md, section 3). Its own SQLite file, which outlives
    # every world; by default `learning.db` next to the world's file. With memory on, the live
    # investigator must consult it; recorded runs were made without it and replay as they were.
    memory_enabled: bool = True
    learning_database_path: Path | None = None
    # Past cases shown to the investigator, and how many of the closest are counted.
    # Loaded into an empty memory at startup (`make fastforward` writes it). Missing: no seed.
    memory_seed_path: Path = BACKEND / "app" / "learning" / "seed" / "memory.json"
    memory_top_k: int = 5
    memory_count_k: int = 20
    # Playbooks (docs/design.md, section 6): per playbook, in tokens of switched-on lessons;
    # and AI lesson drafts a day, each also using one live investigation.
    playbook_max_tokens: int = 600
    lesson_drafts_per_day: int = 20
    # Rule proposals (docs/design.md, section 7): events kept for backtests (about 5.5 hours of
    # the live world at 10 a second), and rounds a day, each also using one live investigation.
    collected_max_events: int = 200_000
    proposal_rounds_per_day: int = 3

    @property
    def learning_path(self) -> Path:
        return self.learning_database_path or self.database_path.with_name("learning.db")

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
    # Scenario levels (docs/design.md, section 5): the run starts at SCENARIO_START_LEVEL and
    # moves up after SCENARIO_LEVEL_AFTER scenarios at the current one; 0 keeps it where it is.
    scenario_start_level: int = 1
    scenario_level_after: int = 20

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

    @property
    def model_prices(self) -> dict[str, tuple[float, float]]:
        """US dollars per million tokens (input, output) of each visitor-key model that is
        not the site's own."""
        return {
            self.openai_model: (
                self.openai_usd_per_million_input_tokens,
                self.openai_usd_per_million_output_tokens,
            ),
            self.anthropic_model: (
                self.anthropic_usd_per_million_input_tokens,
                self.anthropic_usd_per_million_output_tokens,
            ),
            self.deepseek_model: (
                self.deepseek_usd_per_million_input_tokens,
                self.deepseek_usd_per_million_output_tokens,
            ),
        }


@lru_cache
def get_settings() -> Settings:
    return Settings()
