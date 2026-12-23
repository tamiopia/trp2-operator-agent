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


class FrontDoor:
    def __init__(self, engine: Engine | None = None):
        self.engine = engine or Engine()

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
        e.set_session(sess)
        if (args.get("world") or {}).get("mcp_url"):
            e._world = None  # the session's world door wins over env and over a test world
        if args.get("virtual_now"):
            e.control.set("vnow_hint", args["virtual_now"])
        e.enqueue({"id": f"session.started:{sid}", "type": "session.started", "virtual_now": args.get("virtual_now")})
        return {"accepted": True, "session_id": sid}

    def deliver(self, args: dict) -> dict:
        ev = normalize_event(args)
        if ev.get("virtual_now"):
            self.engine.control.set("vnow_hint", ev["virtual_now"])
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
            return {"error": f"unknown tool: {tool}"}
        return fn(args or {})
