"""Models Pi knows, with USD prices per million tokens (input, output), from Groq's model pages
(console.groq.com/docs/models, read Dec 24, 2026). Check them before relying on cost numbers.
Only Groq production models are listed: preview models can be shut down at short notice.
An unknown model still runs; its cost is logged as 0.
"""
PRICES = {
    "groq:openai/gpt-oss-120b": (0.33, 0.71),
    "groq:openai/gpt-oss-20b": (0.17, 0.36),
    "offline:rules": (0.0, 0.0),
}


def cost_usd(spec: str, tokens_in: int, tokens_out: int) -> float:
    pin, pout = PRICES.get(spec, (0.0, 0.0))
    return round(tokens_in / 1e6 * pin + tokens_out / 1e6 * pout, 6)
