"""Helpers for in-process tests: a fresh data dir, a SandboxWorld market and an Engine on the offline brain."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

MARKET = {
    "companies": [
        {"id": "acme", "name": "Acme Pay", "size": 40, "tags": ["fintech", "node", "backend", "api"]},
        {"id": "tiny", "name": "Tiny Co", "size": 6, "tags": ["node", "backend"]},
    ],
    "people": [
        {"id": "ana", "name": "Ana Bekele", "role": "CTO", "company_id": "acme"},
        {"id": "ben", "name": "Ben Tadesse", "role": "engineering manager", "company_id": "acme"},
        {"id": "cai", "name": "Cai Lemma", "role": "founder", "company_id": "tiny"},
    ],
    "owner_people": [
        {"id": "sara", "name": "Sara (sales ops)", "answers": {"rules": "We never contact companies with fewer than 10 people."}},
    ],
}


def fresh_engine(tmp: str | None = None, market: dict | None = None):
    d = Path(tmp or tempfile.mkdtemp(prefix="opagent-"))
    os.environ["OPERATOR_DATA"] = str(d)
    os.environ["OPERATOR_MODEL_MODE"] = "offline"
    os.environ.setdefault("OPERATOR_DIGEST_HOUR", "18")
    from operator_agent.runtime.engine import Engine
    from operator_agent.world.sandbox import SandboxWorld
    world = SandboxWorld(str(d / "sandbox.json"), market=market or MARKET)
    return Engine(world=world, model_mode="offline", data=d), world, d


def ev(id, type, t, **kw):
    return {"id": id, "type": type, "virtual_now": t, **kw}


def sent_to(world, person):
    return [m for m in world.s["sent"] if m["to"] == person]
