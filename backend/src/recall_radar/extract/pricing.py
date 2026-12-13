"""Rough cost estimates for `extract --dry-run`, in USD per million tokens.

From https://platform.claude.com/docs/en/about-claude/pricing (checked 2026-12-13). Prices
change: the bill on https://platform.claude.com is the truth, this is for planning only."""

PRICES = {  # model: (input, output) standard; Message Batches are half
    "claude-haiku-5-5": (0.10, 0.50),  # prompts up to 100K tokens
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-opus-5-5": (4.00, 20.00),
}
CHARS_PER_TOKEN = 3.0  # conservative for identifier-heavy English text on current tokenizers
SYSTEM_TOKENS = 600  # system prompt + JSON schema overhead per request
OUTPUT_TOKENS = 350  # typical extraction size seen on the sample notices


def estimate(model: str, texts_chars: list[int], *, batch: bool) -> dict:
    if model not in PRICES:
        return {"model": model, "requests": len(texts_chars), "usd": None}
    price_in, price_out = PRICES[model]
    tokens_in = sum(c / CHARS_PER_TOKEN + SYSTEM_TOKENS for c in texts_chars)
    tokens_out = OUTPUT_TOKENS * len(texts_chars)
    usd = (tokens_in * price_in + tokens_out * price_out) / 1_000_000
    if batch:
        usd /= 2
    return {
        "model": model,
        "requests": len(texts_chars),
        "input_tokens": int(tokens_in),
        "output_tokens": tokens_out,
        "usd": round(usd, 2),
    }


def cost(model: str, input_tokens: int, output_tokens: int, *, batch: bool = False) -> float | None:
    if model not in PRICES:
        return None
    price_in, price_out = PRICES[model]
    usd = (input_tokens * price_in + output_tokens * price_out) / 1_000_000
    return usd / 2 if batch else usd
