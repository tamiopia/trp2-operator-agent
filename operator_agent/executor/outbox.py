"""Exactly-once for outward actions (decision 4 of the Dec 23 call).

A checkpoint makes a step run AT LEAST once: a LangGraph node can run again after a restart.
So every outward action first gets an outbox row, keyed by a fixed idempotency key, BEFORE the
action. On a retry the executor looks at the row: done -> return the recorded result; pending ->
ask the service whether the attempt went through (lookup by key) before doing anything.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time


class Outbox:
    def __init__(self, path: str):
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None, timeout=30)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.lock = threading.Lock()
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS outbox (key TEXT PRIMARY KEY, kind TEXT, payload TEXT,"
            " status TEXT, result TEXT, created REAL, updated REAL, vtime TEXT)"
        )

    def get(self, key: str):
        with self.lock:
            row = self.db.execute("SELECT status, result FROM outbox WHERE key=?", (key,)).fetchone()
        return None if row is None else {"status": row[0], "result": json.loads(row[1] or "null")}

    def reserve(self, key: str, kind: str, payload: dict, vtime: str = "") -> None:
        with self.lock:
            self.db.execute("INSERT OR IGNORE INTO outbox VALUES (?,?,?,?,?,?,?,?)",
                            (key, kind, json.dumps(payload, default=str), "pending", None, time.time(), time.time(), vtime))

    def done(self, key: str, result: dict) -> None:
        with self.lock:
            self.db.execute("UPDATE outbox SET status='done', result=?, updated=? WHERE key=?",
                            (json.dumps(result, default=str), time.time(), key))

    def count(self, kind: str | None = None, status: str = "done") -> int:
        with self.lock:
            return self._count(kind, status)

    def _count(self, kind, status) -> int:
        if kind:
            return self.db.execute("SELECT COUNT(*) FROM outbox WHERE kind=? AND status=?", (kind, status)).fetchone()[0]
        return self.db.execute("SELECT COUNT(*) FROM outbox WHERE status=?", (status,)).fetchone()[0]

    def rows(self) -> list[dict]:
        with self.lock:
            cur = self.db.execute("SELECT key, kind, status, payload, result, vtime FROM outbox ORDER BY created")
            return [dict(zip(["key", "kind", "status", "payload", "result", "vtime"], r)) for r in cur.fetchall()]


def run_once(outbox: Outbox, key: str, kind: str, payload: dict, do, already_happened, vtime: str = ""):
    """do(key) performs the action, passing the key to the service.
    already_happened(key) asks the service whether a 'pending' attempt went through (None if not)."""
    prior = outbox.get(key)
    if prior and prior["status"] == "done":
        return prior["result"]                      # a repeat is harmless
    if prior and prior["status"] == "pending":
        found = already_happened(key)               # crashed mid-action: look it up, don't resend
        if found is not None:
            outbox.done(key, found)
            return found
    outbox.reserve(key, kind, payload, vtime)
    result = do(key)
    outbox.done(key, result)
    return result
