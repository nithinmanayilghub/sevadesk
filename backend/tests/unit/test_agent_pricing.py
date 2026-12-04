# Unit tests for the price table (story 6.3): the cost of one AI call in USD.
import pytest

from app.modules.agent.pricing import cost_usd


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
