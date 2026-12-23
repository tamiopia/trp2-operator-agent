"""Models Pi knows, with USD prices per million tokens (input, output).
Check the providers' pricing pages before relying on cost numbers: anthropic.com/pricing, groq.com/pricing.
An unknown model still runs; its cost is logged as 0 with a warning in the trace.
"""
PRICES = {
    "anthropic:claude-opus-5-6": (4.00, 20.00),
    "anthropic:claude-sonnet-5-6": (2.00, 10.00),
    "anthropic:claude-haiku-5-5": (0.10, 0.50),
    "groq:openai/gpt-oss-120b": (0.15, 0.60),
    "groq:openai/gpt-oss-20b": (0.075, 0.30),
    "groq:llama-3.3-70b-versatile": (0.59, 0.79),
    "groq:moonshotai/kimi-k2-instruct": (1.00, 3.00),
    "offline:rules": (0.0, 0.0),
}


def cost_usd(spec: str, tokens_in: int, tokens_out: int) -> float:
    pin, pout = PRICES.get(spec, (0.0, 0.0))
    return round(tokens_in / 1e6 * pin + tokens_out / 1e6 * pout, 6)
