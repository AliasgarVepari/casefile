from app.agent.loop import Limits
from app.config import Settings


def test_model_timeouts_leave_room_for_the_final_turn() -> None:
    # First live runs with gemini-4-hydrogen (12 Dec 2026): the turn that writes the case file
    # took 14 to 22 s when it finished, and three runs timed out at the old 30 s / 60 s limits.
    # The owner chose 60 s per request and 120 s per investigation.
    settings = Settings(_env_file=None)

    assert settings.llm_request_timeout_s == 60
    assert settings.agent_timeout_s == 120
    assert Limits().timeout_s == settings.agent_timeout_s


def test_cost_per_case_uses_the_paid_tier_prices() -> None:
    # The owner moved to the paid tier on 12 Dec 2026 (the free tier allows 20 requests a day).
    # gemini-4-hydrogen, https://ai.google.dev/gemini-api/docs/pricing, read that day.
    settings = Settings(_env_file=None)

    assert settings.llm_usd_per_million_input_tokens == 1.50
    assert settings.llm_usd_per_million_output_tokens == 7.50
