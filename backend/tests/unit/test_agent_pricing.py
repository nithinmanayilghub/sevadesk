# Unit tests for the price table (story 6.3): the cost of one AI call in USD.
import pytest

from app.modules.agent.pricing import cost_micro_usd, cost_usd, has_price


def test_haiku_price():
    # 0.10 per 1M input tokens + 0.50 per 1M output tokens.
    assert cost_usd("claude-haiku-5-5", 1_000_000, 1_000_000) == pytest.approx(0.60)


def test_sonnet_price():
    # 2_000 x 2.00 / 1M + 1_000 x 10.00 / 1M = 0.004 + 0.010
    assert cost_usd("claude-sonnet-5-5", 2_000, 1_000) == pytest.approx(0.014)


def test_unknown_model_costs_nothing():
    # Groq's free tier and the fake AI: no bill.
    assert cost_usd("fake", 10, 10) == 0.0


def test_demo_openai_model_has_a_price():
    # The demo runs OpenAI's gpt-6-luna: $0.10 in, $0.50 out per 1M tokens (Standard tier).
    assert cost_usd("gpt-6-luna", 1_000_000, 1_000_000) == pytest.approx(0.60)


# ---------------------------------------------------------------- micro-dollars (story 6.10)
# The monthly wallet counts whole micro-dollars (1 USD = 1_000_000). Price per 1M tokens x tokens
# = micro-dollars, so no float ever goes into Redis.


def test_cost_in_micro_dollars():
    assert cost_micro_usd("gpt-6-luna", 1_000, 100) == 150  # 1000 x 0.10 + 100 x 0.50


def test_micro_cost_rounds_up():
    # 0.1 micro-dollar becomes 1: we never under-count spend.
    assert cost_micro_usd("gpt-6-luna", 1, 0) == 1


def test_only_listed_models_have_a_price():
    assert has_price("gpt-6-luna") is True
    assert has_price("fake") is False
    assert cost_micro_usd("fake", 10, 10) == 0
