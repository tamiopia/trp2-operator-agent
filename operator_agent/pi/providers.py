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


class GroqProvider:
    """Groq through the official `groq` SDK (GROQ_API_KEY).

    Output: Structured Outputs with `strict: true` (constrained decoding to the action schema), which
    Groq supports for openai/gpt-oss-120b and openai/gpt-oss-20b. If a model rejects json_schema, the
    provider drops to JSON object mode for that model and the result is still validated by pydantic.
    `reasoning_effort` comes from the agent record's `effort` (low, medium, high)."""

    name = "groq"

    def __init__(self):
        import groq
        self.groq = groq
        self.client = groq.Groq(max_retries=0, timeout=float(os.environ.get("PI_TIMEOUT_S", "60")))
        self.no_schema: set[str] = set()   # models that rejected json_schema
        self.no_effort: set[str] = set()   # models that rejected reasoning_effort

    @staticmethod
    def available() -> bool:
        return bool(os.environ.get("GROQ_API_KEY"))

    def _kw(self, model, system, user, schema, max_tokens, effort):
        kw = dict(model=model, max_completion_tokens=max(int(max_tokens), 2048), temperature=0,
                  messages=[{"role": "system", "content": system}, {"role": "user", "content": user}])
        if model in self.no_schema:
            kw["messages"][0]["content"] = system + "\n\nReturn ONLY one JSON object with exactly these keys: " + \
                ", ".join(schema["properties"]) + ". Use '' , 0, false or [] for fields that do not apply."
            kw["response_format"] = {"type": "json_object"}
        else:
            kw["response_format"] = {"type": "json_schema", "json_schema": {"name": "action", "schema": schema, "strict": True}}
        if effort and model not in self.no_effort and "gpt-oss" in model:
            kw["reasoning_effort"] = effort
        return kw

    def complete(self, model, system, user, schema, max_tokens, effort):
        g = self.groq
        for _ in range(3):  # at most: drop reasoning_effort, drop json_schema, then give up
            try:
                resp = self.client.chat.completions.create(**self._kw(model, system, user, schema, max_tokens, effort))
                break
            except (g.RateLimitError, g.APITimeoutError, g.APIConnectionError, g.InternalServerError) as e:
                raise Retryable(f"groq: {type(e).__name__}: {e}") from e
            except g.BadRequestError as e:
                msg = str(e).lower()
                if "reasoning_effort" in msg and model not in self.no_effort:
                    self.no_effort.add(model)
                    continue
                if ("json_schema" in msg or "response_format" in msg or "structured" in msg) and model not in self.no_schema:
                    self.no_schema.add(model)
                    continue
                raise Fatal(f"groq: 400: {str(e)[:200]}") from e
            except g.APIStatusError as e:
                if getattr(e, "status_code", 0) in (408, 409, 429, 498, 500, 502, 503, 504):
                    raise Retryable(f"groq: {e.status_code}") from e
                raise Fatal(f"groq: {getattr(e, 'status_code', '?')}: {str(e)[:200]}") from e
        else:
            raise Fatal("groq: request rejected")
        choice = resp.choices[0]
        if choice.finish_reason not in (None, "stop"):  # length, tool_calls ...: run nothing
            raise Fatal(f"groq: finish_reason={choice.finish_reason}")
        text = choice.message.content or ""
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
