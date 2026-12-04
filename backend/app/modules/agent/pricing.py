# The price of one AI call (story 6.3): Langfuse shows it, and the daily cost alert adds it up.
# List prices in USD per 1 million tokens (Standard tier; Anthropic: prompts under 100K tokens; ours are
# far smaller). A model not in the table costs 0: Groq's free tier and the fake AI.
# Update this table when a price or the demo model changes.
PRICES_PER_MILLION: dict[str, tuple[float, float]] = {
    # model id: (input price, output price)
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
    # OpenAI, the demo's AI (checked 2026-12-04 on developers.openai.com/api/docs/pricing).
    "gpt-6-luna": (0.10, 0.50),
}


def cost_usd(model_id: str, input_tokens: int, output_tokens: int) -> float:
    """The USD cost of one call with these token counts."""
    input_price, output_price = PRICES_PER_MILLION.get(model_id, (0.0, 0.0))
    return (input_tokens * input_price + output_tokens * output_price) / 1_000_000
