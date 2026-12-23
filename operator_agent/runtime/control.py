"""The kill switch, in its own table so the front door can flip it from any thread, at once.
Every outward action passes kill_gate, which reads this flag just before executing (R11)."""
from __future__ import annotations

import sqlite3
import threading
import time


class Control:
    def __init__(self, path: str):
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None, timeout=30)
        self.db.execute("CREATE TABLE IF NOT EXISTS control (k TEXT PRIMARY KEY, v TEXT, at REAL)")
        self.lock = threading.Lock()

    def set(self, k: str, v: str) -> None:
        with self.lock:
            self.db.execute("INSERT OR REPLACE INTO control VALUES (?,?,?)", (k, v, time.time()))

    def get(self, k: str, default: str | None = None) -> str | None:
        with self.lock:
            r = self.db.execute("SELECT v FROM control WHERE k=?", (k,)).fetchone()
        return r[0] if r else default

    def killed(self) -> bool:
        return self.get("kill", "0") == "1"
