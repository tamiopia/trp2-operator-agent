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


SCHEMA_MISS = ("does not match the expected schema", "json_validate_failed")


def _failed_generation(e) -> str:
    """What the model wrote when Groq rejected it for not matching the schema (Groq sends it back)."""
    body = getattr(e, "body", None)
    for d in (body, (body or {}).get("error") if isinstance(body, dict) else None):
        if isinstance(d, dict) and isinstance(d.get("failed_generation"), str):
            return d["failed_generation"]
    return ""


class GroqProvider:
    """Groq through the official `groq` SDK (GROQ_API_KEY).

    Output: Structured Outputs (`json_schema`, `strict: true`) first. Groq checks the answer against the
    schema after the model writes it, and on gpt-oss it can reject an answer with 400 "Generated JSON does
    not match the expected schema", returning what the model wrote as `failed_generation`. Then:
      1. the provider repairs that answer locally (schema.repair: missing fields, a number sent as text, a
         kind spelled "send_email") and uses it if it reads as one action; Groq reports no tokens for it;
      2. otherwise it asks the same model once more in JSON object mode with the shape spelled out, and
         repairs and checks that answer locally;
      3. after two schema misses a model stays in JSON object mode for the rest of the process.
    A model that rejects json_schema outright also goes to JSON object mode. Code still checks every
    action against the owner's rules afterwards. `reasoning_effort` comes from the agent record."""

    name = "groq"
    MISSES_BEFORE_JSON_MODE = 2

    def __init__(self):
        import groq
        self.groq = groq
        self.client = groq.Groq(max_retries=0, timeout=float(os.environ.get("PI_TIMEOUT_S", "20")))
        self.no_schema: set[str] = set()   # models now asked in JSON object mode
        self.no_effort: set[str] = set()   # models that rejected reasoning_effort
        self.misses: dict[str, int] = {}   # schema misses per model

    @staticmethod
    def available() -> bool:
        return bool(os.environ.get("GROQ_API_KEY"))

    def _kw(self, model, system, user, schema, max_tokens, effort, json_mode):
        kw = dict(model=model, max_completion_tokens=max(int(max_tokens), 2048), temperature=0,
                  messages=[{"role": "system", "content": system}, {"role": "user", "content": user}])
        if json_mode:
            from .schema import schema_hint
            kw["messages"][0]["content"] = system + "\n\n" + schema_hint()
            kw["response_format"] = {"type": "json_object"}
        else:
            kw["response_format"] = {"type": "json_schema", "json_schema": {"name": "action", "schema": schema, "strict": True}}
        if effort and model not in self.no_effort and "gpt-oss" in model:
            kw["reasoning_effort"] = effort
        return kw

    def _miss(self, model) -> bool:
        """Count a schema miss; True when this model now moves to JSON object mode for good."""
        self.misses[model] = self.misses.get(model, 0) + 1
        if self.misses[model] >= self.MISSES_BEFORE_JSON_MODE and model not in self.no_schema:
            self.no_schema.add(model)
            return True
        return False

    def complete(self, model, system, user, schema, max_tokens, effort):
        from .schema import repair
        g = self.groq
        json_mode = model in self.no_schema
        notes: list[str] = []
        for _ in range(4):  # at most: drop reasoning_effort, one JSON-object retry, then give up
            try:
                resp = self.client.chat.completions.create(**self._kw(model, system, user, schema, max_tokens, effort, json_mode))
                break
            except (g.RateLimitError, g.APITimeoutError, g.APIConnectionError, g.InternalServerError) as e:
                raise Retryable(f"groq: {type(e).__name__}: {e}") from e
            except g.BadRequestError as e:
                msg = str(e).lower()
                if "reasoning_effort" in msg and model not in self.no_effort:
                    self.no_effort.add(model)
                    continue
                if any(s in msg for s in SCHEMA_MISS):
                    if self._miss(model):
                        notes.append("model moved to JSON object mode after repeated schema misses")
                    gen = _failed_generation(e)
                    if gen:
                        try:
                            act, fixes = repair(_parse_json(gen))
                            act["_pi"] = {"via": "failed_generation", "fixes": fixes, "notes": notes,
                                          "tokens": "not reported by Groq for a rejected answer"}
                            return act, 0, 0
                        except (Fatal, ValueError) as re_err:
                            notes.append(f"rejected answer not usable: {re_err}"[:160])
                    if not json_mode:
                        json_mode = True
                        notes.append("asked again in JSON object mode")
                        continue
                    raise Fatal(f"groq: 400 schema mismatch, also in JSON object mode ({'; '.join(notes)[:160]})") from e
                if ("json_schema" in msg or "response_format" in msg or "structured" in msg) and not json_mode:
                    self.no_schema.add(model)
                    json_mode = True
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
        try:
            act, fixes = repair(_parse_json(choice.message.content or ""))
        except ValueError as e:
            raise Fatal(f"groq: answer is not one action: {e}") from e
        if fixes or notes or json_mode:
            act["_pi"] = {"via": "json_object" if json_mode else "json_schema", "fixes": fixes, "notes": notes}
        u = resp.usage
        return act, int(getattr(u, "prompt_tokens", 0) or 0), int(getattr(u, "completion_tokens", 0) or 0)
