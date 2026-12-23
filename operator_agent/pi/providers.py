"""Provider adapters. Each takes (model, system, user_json, schema, max_tokens, effort) and returns
(dict_action, tokens_in, tokens_out). Errors are raised as Retryable or Fatal so the runtime can
decide between backoff, the next model in the chain, or a safe hand-off.
"""
from __future__ import annotations

import json
import os


class Retryable(Exception):
    """429, timeout, connection error, 5xx: try again after a backoff."""


class Fatal(Exception):
    """Bad request, auth, refusal, unparseable output: move to the next model in the chain."""


def _parse_json(text: str) -> dict:
    text = (text or "").strip()
    if text.startswith("```"):
        text = text.strip("`")
        text = text[text.find("{"):]
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < 0:
        raise Fatal(f"no JSON object in model output: {text[:120]!r}")
    try:
        return json.loads(text[start:end + 1])
    except json.JSONDecodeError as e:
        raise Fatal(f"bad JSON from model: {e}") from e


class AnthropicProvider:
    """Claude through the official `anthropic` SDK (ANTHROPIC_API_KEY from the Claude Console).
    Structured output via output_config.format (json_schema). Server-side refusal fallback is on
    (beta server-side-fallback-2026-07-01, fallbacks="default"); if the API rejects that beta, the
    call is repeated once without it."""

    name = "anthropic"

    def __init__(self):
        import anthropic  # noqa: F401
        self.anthropic = anthropic
        self.client = anthropic.Anthropic(max_retries=0, timeout=float(os.environ.get("PI_TIMEOUT_S", "60")))
        self.use_fallbacks = os.environ.get("PI_ANTHROPIC_FALLBACKS", "1") == "1"

    @staticmethod
    def available() -> bool:
        # an API key, an auth token, or a profile from `ant auth login` (the SDK reads it itself)
        return bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")
                    or os.environ.get("ANTHROPIC_PROFILE") or os.path.isdir(os.path.expanduser("~/.config/anthropic")))

    def complete(self, model, system, user, schema, max_tokens, effort):
        a = self.anthropic
        kw = dict(model=model, max_tokens=max(max_tokens, 1024), system=system,
                  messages=[{"role": "user", "content": user}],
                  output_config={"effort": effort or "low", "format": {"type": "json_schema", "schema": schema}})
        try:
            if self.use_fallbacks:
                try:
                    resp = self.client.beta.messages.create(betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kw)
                except a.BadRequestError as e:
                    if "fallback" not in str(e).lower():
                        raise
                    self.use_fallbacks = False
                    resp = self.client.messages.create(**kw)
            else:
                resp = self.client.messages.create(**kw)
        except (a.RateLimitError, a.APITimeoutError, a.APIConnectionError, a.InternalServerError) as e:
            raise Retryable(f"anthropic: {type(e).__name__}: {e}") from e
        except a.APIStatusError as e:
            if getattr(e, "status_code", 0) in (408, 409, 429, 500, 502, 503, 504, 529):
                raise Retryable(f"anthropic: {e.status_code}") from e
            raise Fatal(f"anthropic: {getattr(e, 'status_code', '?')}: {str(e)[:200]}") from e
        if resp.stop_reason != "end_turn":  # refusal, max_tokens, schema_enforcement_failed: run nothing
            raise Fatal(f"anthropic: stop_reason={resp.stop_reason}")
        text = next((b.text for b in reversed(resp.content) if getattr(b, "type", "") == "text"), "")
        u = resp.usage
        return _parse_json(text), int(u.input_tokens or 0), int(u.output_tokens or 0)


class GroqProvider:
    """Groq through the official `groq` SDK (GROQ_API_KEY). JSON mode, then validated by pydantic."""

    name = "groq"

    def __init__(self):
        import groq
        self.groq = groq
        self.client = groq.Groq(max_retries=0, timeout=float(os.environ.get("PI_TIMEOUT_S", "60")))

    @staticmethod
    def available() -> bool:
        return bool(os.environ.get("GROQ_API_KEY"))

    def complete(self, model, system, user, schema, max_tokens, effort):
        g = self.groq
        sys = system + "\n\nReturn ONLY one JSON object with exactly these keys: " + ", ".join(schema["properties"]) + \
            ". Use '' , 0, false or [] for fields that do not apply."
        try:
            resp = self.client.chat.completions.create(
                model=model, max_tokens=max_tokens, temperature=0,
                messages=[{"role": "system", "content": sys}, {"role": "user", "content": user}],
                response_format={"type": "json_object"})
        except (g.RateLimitError, g.APITimeoutError, g.APIConnectionError, g.InternalServerError) as e:
            raise Retryable(f"groq: {type(e).__name__}: {e}") from e
        except g.APIStatusError as e:
            if getattr(e, "status_code", 0) in (408, 409, 429, 500, 502, 503, 504):
                raise Retryable(f"groq: {e.status_code}") from e
            raise Fatal(f"groq: {getattr(e, 'status_code', '?')}: {str(e)[:200]}") from e
        text = resp.choices[0].message.content or ""
        u = resp.usage
        return _parse_json(text), int(getattr(u, "prompt_tokens", 0) or 0), int(getattr(u, "completion_tokens", 0) or 0)


class OfflineProvider:
    """The deterministic rule brain (pi/offline.py). Free and repeatable."""

    name = "offline"

    @staticmethod
    def available() -> bool:
        return True

    def complete(self, model, system, user, schema, max_tokens, effort):
        from .offline import propose
        return propose(json.loads(user)), 0, 0
