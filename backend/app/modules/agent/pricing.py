# The price of one AI call (stories 6.3, 6.10): Langfuse shows it, the daily cost alert adds it up,
# and the monthly wallet (cap.py) counts it.
# List prices in USD per 1 million tokens (Standard tier; Anthropic: prompts under 100K tokens; ours are
# far smaller). A model not in the table costs 0: only the FREE ones may be missing (Groq's free tier
# and the fake AI). A paid model with no price would cost $0 in the wallet, so the budget could never
# stop it: get_ai() refuses to start one (story 6.10, fail closed).
# Update this table when a price or the demo model changes.
import math

PRICES_PER_MILLION: dict[str, tuple[float, float]] = {
    # model id: (input price, output price)
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
    # OpenAI, the demo's AI (checked 2026-12-04 on developers.openai.com/api/docs/pricing).
    "gpt-6-luna": (0.10, 0.50),
}


def has_price(model_id: str) -> bool:
    return model_id in PRICES_PER_MILLION


def cost_usd(model_id: str, input_tokens: int, output_tokens: int) -> float:
    """The USD cost of one call with these token counts."""
    input_price, output_price = PRICES_PER_MILLION.get(model_id, (0.0, 0.0))
    return (input_tokens * input_price + output_tokens * output_price) / 1_000_000


def cost_micro_usd(model_id: str, input_tokens: int, output_tokens: int) -> int:
    """The same cost in whole micro-dollars (1 USD = 1_000_000), for the Redis wallet.

    USD per 1M tokens x tokens = micro-dollars, so no division is needed. Rounded UP: the wallet
    may count a little too much, never too little."""
    input_price, output_price = PRICES_PER_MILLION.get(model_id, (0.0, 0.0))
    return math.ceil(input_tokens * input_price + output_tokens * output_price)
