"""One JSONL line per step: thread, node, agent, trigger, context size, registry versions, model,
cost, action, tier and the rule that decided it. Secrets never go in (world tokens are not in state)."""
from __future__ import annotations

import json
import os
import threading
import time


class Tracer:
    def __init__(self, path: str):
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self.path = path
        self.lock = threading.Lock()
        self.run_path = None   # runs/<session_id>/steps.jsonl: the same lines, one file per Sim Hours run

    def set_run(self, run_dir) -> None:
        os.makedirs(run_dir, exist_ok=True)
        self.run_path = os.path.join(str(run_dir), "steps.jsonl")

    def step(self, **fields) -> None:
        fields.setdefault("wall", time.time())
        fields["pid"] = os.getpid()
        line = json.dumps(fields, default=str)
        with self.lock:
            with open(self.path, "a") as f:
                f.write(line + "\n")
            if self.run_path:
                with open(self.run_path, "a") as f:
                    f.write(line + "\n")

    def read(self) -> list[dict]:
        if not os.path.exists(self.path):
            return []
        out = []
        for line in open(self.path):
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                pass
        return out
