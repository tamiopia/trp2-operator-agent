"""Pi runtime: one entry point for every agent's model call (see __init__ for the design)."""
from __future__ import annotations

import json
import os
import random
import sqlite3
import threading
import time
from dataclasses import dataclass, field

from pydantic import ValidationError

from .catalog import cost_usd
from .providers import AnthropicProvider, Fatal, GroqProvider, OfflineProvider, Retryable
from .schema import ActionOut, action_json_schema, blank

PROVIDERS = {"anthropic": AnthropicProvider, "groq": GroqProvider, "offline": OfflineProvider}


@dataclass
class PiResult:
    action: dict | None
    spec: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd: float = 0.0
    attempts: list = field(default_factory=list)
    over_budget: bool = False
    error: str = ""


class Pi:
    def __init__(self, db_path: str, mode: str | None = None, sleep=time.sleep):
        """mode: auto (default: live providers whose key is set, then offline), offline, live."""
        self.mode = (mode or os.environ.get("OPERATOR_MODEL_MODE", "auto")).lower()
        self.db = sqlite3.connect(db_path, check_same_thread=False, isolation_level=None, timeout=30)
        self.db.execute("CREATE TABLE IF NOT EXISTS model_calls (at REAL, vday TEXT, agent TEXT, spec TEXT, ok INTEGER,"
                        " tokens_in INTEGER, tokens_out INTEGER, cost_usd REAL, error TEXT)")
        self.lock = threading.Lock()
        self._clients: dict = {}
        self.sleep = sleep
        self.max_attempts = int(os.environ.get("PI_MAX_ATTEMPTS", "4"))
        self.base_delay = float(os.environ.get("PI_BACKOFF_BASE_S", "1.0"))

    # ---- routing -------------------------------------------------------------
    def chain(self, primary: str, fallback: list[str]) -> list[str]:
        specs = [primary, *fallback]
        if self.mode == "offline":
            return ["offline:rules"]
        out = []
        for s in specs:
            prov = s.split(":", 1)[0]
            cls = PROVIDERS.get(prov)
            if cls is None:
                continue
            if prov == "offline" and self.mode == "live":
                continue
            if cls.available():
                out.append(s)
        if not out and self.mode != "live":
            out = ["offline:rules"]
        return out

    def _client(self, prov: str):
        if prov not in self._clients:
            self._clients[prov] = PROVIDERS[prov]()
        return self._clients[prov]

    # ---- spend ---------------------------------------------------------------
    def spent(self, agent: str, vday: str) -> float:
        with self.lock:
            r = self.db.execute("SELECT COALESCE(SUM(cost_usd),0) FROM model_calls WHERE agent=? AND vday=?", (agent, vday)).fetchone()
        return float(r[0])

    def spent_total(self, vday: str | None = None) -> float:
        with self.lock:
            if vday:
                return float(self.db.execute("SELECT COALESCE(SUM(cost_usd),0) FROM model_calls WHERE vday=?", (vday,)).fetchone()[0])
            return float(self.db.execute("SELECT COALESCE(SUM(cost_usd),0) FROM model_calls").fetchone()[0])

    def _log(self, vday, agent, spec, ok, tin, tout, cost, err):
        with self.lock:
            self.db.execute("INSERT INTO model_calls VALUES (?,?,?,?,?,?,?,?,?)",
                            (time.time(), vday, agent, spec, int(ok), tin, tout, cost, err[:300]))

    # ---- the call ------------------------------------------------------------
    def propose(self, agent, system: str, pack: dict, vday: str = "") -> PiResult:
        m = agent.model
        res = PiResult(action=None)
        if self.spent(agent.id, vday) >= m.max_cost_usd_per_day:
            res.over_budget = True
        user = json.dumps(pack, default=str)
        schema = action_json_schema()
        for spec in self.chain(m.primary, m.fallback):
            prov, model = spec.split(":", 1)
            if res.over_budget and prov != "offline":
                res.attempts.append({"spec": spec, "skipped": "over budget"})
                continue
            client = self._client(prov)
            for attempt in range(1, self.max_attempts + 1):
                try:
                    raw, tin, tout = client.complete(model, system, user, schema, m.max_output_tokens, m.effort)
                    action = ActionOut(**{**blank(), **raw}).model_dump()
                    cost = cost_usd(spec, tin, tout)
                    self._log(vday, agent.id, spec, True, tin, tout, cost, "")
                    res.action, res.spec, res.tokens_in, res.tokens_out, res.cost_usd = action, spec, tin, tout, cost
                    res.attempts.append({"spec": spec, "attempt": attempt, "ok": True})
                    return res
                except Retryable as e:
                    self._log(vday, agent.id, spec, False, 0, 0, 0.0, str(e))
                    res.attempts.append({"spec": spec, "attempt": attempt, "retryable": str(e)[:160]})
                    if attempt < self.max_attempts:  # exponential backoff with full jitter
                        self.sleep(random.uniform(0, self.base_delay * (2 ** (attempt - 1))))
                        continue
                except (Fatal, ValidationError, KeyError, TypeError, ValueError) as e:
                    self._log(vday, agent.id, spec, False, 0, 0, 0.0, str(e))
                    res.attempts.append({"spec": spec, "attempt": attempt, "fatal": str(e)[:160]})
                break  # next model in the chain
        res.error = "every model in the chain failed"
        return res
