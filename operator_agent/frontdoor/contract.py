"""The operator contract's front door: describe, start_session, deliver, status, stop.

deliver() only dedupes and queues, then answers at once; a worker thread does the thinking.
(Week 2 lesson: runs 4 and 5 were lost because the endpoint answered too slowly.)
The exact input/output schemas of the real contract are on the Sim Hours operator contract page;
these handlers accept the common shapes (flat event, {event: {...}}, {payload: {...}}).
"""
from __future__ import annotations

import os
import uuid

from .. import __version__
from ..runtime.engine import Engine

CONTRACT_VERSION = "1"
# One id per running process. Every answer carries it, so a test bed can see when two agent
# processes answer the same relay (each with its own memory), which breaks every exactly-once rule.
INSTANCE_ID = uuid.uuid4().hex[:12]


def normalize_event(args: dict) -> dict:
    ev = dict(args.get("event") or args)
    payload = ev.pop("payload", None) or {}
    if isinstance(payload, dict):
        for k, v in payload.items():
            ev.setdefault(k, v)
    ev["id"] = str(ev.get("id") or ev.get("event_id") or ev.get("idempotency_key") or ev.get("delivery_id") or uuid.uuid4())
    ev["type"] = ev.get("type") or ev.get("kind") or ev.get("event_type") or "unknown"
    if "virtual_now" not in ev and args.get("virtual_now"):
        ev["virtual_now"] = args["virtual_now"]
    return ev


def _safe(sid: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in sid)[:120]


class FrontDoor:
    """Each session gets its own data folder (data/sessions/<session_id>/), so one agent process can
    serve many practice runs, and a restart finds the current session from data/current_session."""

    def __init__(self, engine: Engine | None = None):
        if engine is None:
            from ..config import data_dir
            base = data_dir()
            ptr = base / "current_session"
            cur = ptr.read_text().strip() if ptr.exists() else ""
            sub = base / "sessions" / cur if cur else base
            sub.mkdir(parents=True, exist_ok=True)
            (sub / "traces").mkdir(exist_ok=True)
            engine = Engine(data=sub)
            self._base = base
        else:
            self._base = None
        self.engine = engine

    def describe(self, args: dict | None = None) -> dict:
        reg = self.engine.reg
        models = sorted({s for a in reg.agents.values() for s in [a.model.primary, *a.model.fallback]})
        return {"contract": "operator", "contract_version": CONTRACT_VERSION, "name": "trp2-operator-agent", "version": __version__,
                "repo_url": os.environ.get("OPERATOR_REPO_URL", "https://github.com/tamiopia/trp2-operator-agent"),
                "agents": sorted(reg.agents), "products": sorted(reg.products), "models": models,
                "registry_versions": reg.version_stamp(), "tools": ["describe", "start_session", "deliver", "status", "stop"]}

    def start_session(self, args: dict) -> dict:
        e = self.engine
        sid = str(args.get("session_id") or args.get("run_id") or uuid.uuid4())
        sess = {"session_id": sid, "brief": args.get("brief"), "goal": args.get("goal"), "world": args.get("world") or {},
                "started_at": args.get("virtual_now"), "owner": args.get("owner")}
        if e.session().get("session_id") == sid:
            return {"accepted": True, "session_id": sid, "duplicate": True}
        if self._base is not None and e.session().get("session_id") not in (None, sid):
            sub = self._base / "sessions" / _safe(sid)       # a new session: a fresh data folder
            (sub / "traces").mkdir(parents=True, exist_ok=True)
            with e.work_lock:
                self.engine = e = Engine(data=sub)
            (self._base / "current_session").write_text(_safe(sid))
        elif self._base is not None:
            (self._base / "current_session").write_text("")  # first session uses the base folder
        e.set_session(sess)
        if (args.get("world") or {}).get("mcp_url"):
            e._world = None  # the session's world door wins over env and over a test world
        if args.get("virtual_now"):
            e.control.set("vnow_hint", args["virtual_now"])
            e.control.set("first_vnow", args["virtual_now"])
        e.enqueue({"id": f"session.started:{sid}", "type": "session.started", "virtual_now": args.get("virtual_now")})
        return {"accepted": True, "session_id": sid}

    def deliver(self, args: dict) -> dict:
        ev = normalize_event(args)
        if ev.get("virtual_now"):
            self.engine.control.set("vnow_hint", ev["virtual_now"])
            if not self.engine.control.get("first_vnow"):
                self.engine.control.set("first_vnow", ev["virtual_now"])
        fresh = self.engine.enqueue(ev)
        return {"accepted": True, "duplicate": not fresh, "event_id": ev["id"]}

    def status(self, args: dict | None = None) -> dict:
        st = self.engine.status()
        st["session_id"] = self.engine.session().get("session_id")
        return st

    def stop(self, args: dict | None = None) -> dict:
        args = args or {}
        if args.get("resume"):
            self.engine.enqueue({"id": f"control.resume:{uuid.uuid4()}", "type": "control.resume"})
            return {"stopped": False, "resuming": True}
        self.engine.control.set("kill", "1")  # every execute passes kill_gate; takes effect at once
        return {"stopped": True, "killed": True}

    def call(self, tool: str, args: dict) -> dict:
        fn = {"describe": self.describe, "start_session": self.start_session, "deliver": self.deliver,
              "status": self.status, "stop": self.stop}.get(tool)
        if fn is None:
            return {"error": f"unknown tool: {tool}", "instance": INSTANCE_ID}
        out = fn(args or {})
        if isinstance(out, dict):
            out.setdefault("instance", INSTANCE_ID)
        return out
