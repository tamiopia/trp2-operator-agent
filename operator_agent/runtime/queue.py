"""The event queue (SQLite, in data/operator.db). deliver() writes here and returns at once; the
worker drains it. An event that was being worked on when the process died is offered again."""
from __future__ import annotations

import json
import sqlite3
import threading
import time


class Queue:
    def __init__(self, path: str):
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None, timeout=30)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("CREATE TABLE IF NOT EXISTS q (id TEXT PRIMARY KEY, event TEXT, state TEXT, at REAL, vtime TEXT, error TEXT)")
        self.lock = threading.Lock()

    def put(self, event: dict) -> bool:
        with self.lock:
            cur = self.db.execute("INSERT OR IGNORE INTO q VALUES (?,?,?,?,?,?)",
                                  (event["id"], json.dumps(event, default=str), "new", time.time(), event.get("virtual_now", ""), None))
            return cur.rowcount == 1

    def next(self):
        with self.lock:
            row = self.db.execute("SELECT id, event FROM q WHERE state IN ('new','working') ORDER BY at, rowid LIMIT 1").fetchone()
            if not row:
                return None
            self.db.execute("UPDATE q SET state='working' WHERE id=?", (row[0],))
        return json.loads(row[1])

    def finish(self, eid: str, error: str | None = None) -> None:
        with self.lock:
            self.db.execute("UPDATE q SET state=?, error=? WHERE id=?", ("error" if error else "done", error, eid))

    def pending(self, limit: int = 50) -> list[dict]:
        """Events waiting their turn (not the one being worked on)."""
        with self.lock:
            cur = self.db.execute("SELECT event FROM q WHERE state='new' ORDER BY at, rowid LIMIT ?", (limit,))
            return [json.loads(r[0]) for r in cur.fetchall()]

    def size(self) -> int:
        with self.lock:
            return self.db.execute("SELECT COUNT(*) FROM q WHERE state IN ('new','working')").fetchone()[0]

    def hold(self, event: dict) -> bool:
        """A step whose models failed: kept, and offered again when release_held() runs (next tick)."""
        with self.lock:
            cur = self.db.execute("INSERT OR IGNORE INTO q VALUES (?,?,?,?,?,?)",
                                  (event["id"], json.dumps(event, default=str), "held", time.time(), event.get("virtual_now", ""), None))
            return cur.rowcount == 1

    def release_held(self) -> int:
        with self.lock:
            return self.db.execute("UPDATE q SET state='new', at=? WHERE state='held'", (time.time(),)).rowcount

    def held(self) -> int:
        with self.lock:
            return self.db.execute("SELECT COUNT(*) FROM q WHERE state='held'").fetchone()[0]

    def in_flight(self, limit: int = 50) -> list[str]:
        with self.lock:
            cur = self.db.execute("SELECT id FROM q WHERE state IN ('new','working') ORDER BY at, rowid LIMIT ?", (limit,))
            return [r[0] for r in cur.fetchall()]

    def working_at_start(self) -> int:
        """Events that were being worked on when the process stopped (offered again on start)."""
        with self.lock:
            return self.db.execute("SELECT COUNT(*) FROM q WHERE state='working'").fetchone()[0]

    def errors(self) -> list[dict]:
        with self.lock:
            cur = self.db.execute("SELECT id, error FROM q WHERE state='error'")
            return [{"id": a, "error": b} for a, b in cur.fetchall()]
