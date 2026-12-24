"""Pi: the one runtime every agent's model call goes through.

Modelled on pi-ai's unified provider API (one `complete()` for every provider, model ids written as
`provider:model`, cost tracked per call), written in Python because the agent is Python.

- one provider: groq (official SDK; production models openai/gpt-oss-120b and openai/gpt-oss-20b,
  with strict Structured Outputs). There is no offline brain: every decision comes from Groq. When
  both models fail, the step is held and retried on a later tick (runtime/engine.py), never answered
  from rules. A new provider is one class in providers.py.
- each agent record names a primary model and a fallback chain (static routing, decision 2)
- retries with exponential backoff and jitter on 429s, timeouts and 5xx (decision 3)
- every call is logged with the agent name, provider, model, tokens and cost (model_calls table)
- a cost guard: an agent over its daily budget gets no call; its step is held until the next day
"""
from .runtime import Pi, PiResult  # noqa: F401
from .schema import ACTION_KINDS, ActionOut, action_json_schema  # noqa: F401
