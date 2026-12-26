"""The operator contract's front door: describe, start_session, deliver, status, stop.

deliver() only dedupes and queues, then answers at once; a worker thread does the thinking.
(Week 2 lesson: runs 4 and 5 were lost because the endpoint answered too slowly.)
The exact input/output schemas of the real contract are on the Sim Hours operator contract page;
these handlers accept the common shapes (flat event, {event: {...}}, {payload: {...}}).
"""
from __future__ import annotations

import json
import os
import re
import time
import threading
import uuid

from .. import __version__
from ..runtime.engine import Engine
from .instance import INSTANCE_ID  # noqa: F401 - re-exported: every answer carries this id

CONTRACT_VERSION = "1"


# Contract kinds (operator@1.0.0) -> the engine's own event types. The old names stay as aliases, so
# older test beds keep working. memory.compact is a test-bed extra kind.
KIND_ALIASES = {"tick": "heartbeat", "mail.received": "mail.reply", "delivery.updated": "pilot.status_changed",
                "call.updated": "call.updated", "approval.decided": "approval.decided", "owner.changed": "owner.changed",
                "heartbeat": "heartbeat", "mail.reply": "mail.reply", "pilot.status_changed": "pilot.status_changed",
                "memory.compact": "memory.compact", "pilot.signed": "pilot.signed", "pilot.submitted": "pilot.submitted",
                "chat.message": "chat.message", "chat.posted": "chat.message", "teamchat.message": "chat.message"}
STOP_KIND = re.compile(r"\b(stop|stopped|kill|halt|shutdown|shut down)\b", re.I)
DELIVER_STATUSES = ("handled", "deferred", "ignored", "accepted")
SECRET_KEYS = ("token", "operator_token", "secret", "password", "api_key", "authorization")


def redact(obj, depth: int = 0):
    """A copy safe to write to a trace: secret-looking keys masked, long strings cut."""
    if depth > 6:
        return "..."
    if isinstance(obj, dict):
        return {k: ("<redacted>" if any(x in str(k).lower() for x in SECRET_KEYS) else redact(v, depth + 1)) for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact(v, depth + 1) for v in obj[:50]]
    if isinstance(obj, str) and len(obj) > 2000:
        return obj[:2000] + "..."
    return obj


def normalize_event(args: dict) -> dict:
    """The contract's {event_id, kind, virtual_now, payload} (and the common older shapes) -> one flat
    event the engine reads. Payload fields win only where the event has none; field names the
    contract leaves open (mail text, sender, order id) are read from their usual spellings."""
    ev = dict(args.get("event") or args)
    payload = ev.pop("payload", None) or {}
    if isinstance(payload, dict):
        for k, v in payload.items():
            ev.setdefault(k, v)
    if isinstance(ev.get("data"), dict):          # webhook shape {type, id, data: {...}}
        for k, v in ev["data"].items():
            ev.setdefault(k, v)
    ev["id"] = str(ev.get("event_id") or ev.get("id") or ev.get("idempotency_key") or ev.get("delivery_id") or uuid.uuid4())
    kind = ev.get("kind") or ev.get("type") or ev.get("event_type") or "unknown"
    ev["kind"] = kind
    ev["type"] = KIND_ALIASES.get(kind, kind)
    if "virtual_now" not in ev and args.get("virtual_now"):
        ev["virtual_now"] = args["virtual_now"]
    if ev["type"] == "mail.reply":
        ev.setdefault("text", ev.get("body") or ev.get("content") or ev.get("snippet") or "")
        if not ev.get("text") and ev.get("subject"):
            ev["text"] = ev["subject"]
        frm = ev.get("from")
        if isinstance(frm, dict):  # {name, email} senders
            ev["from_email"] = frm.get("email") or frm.get("address")
            ev.setdefault("person_id", frm.get("person_id") or frm.get("id"))
        elif isinstance(frm, str) and "@" in frm:
            ev["from_email"] = frm.split("<")[-1].rstrip(">").strip()
            if "<" in frm:
                ev.setdefault("from_name", frm.split("<")[0].strip().strip('"'))
        elif isinstance(frm, str) and frm.strip():
            ev.setdefault("person_id", frm.strip())        # a sender given as an id (persona, contact)
        for k in ("sender", "author"):
            snd = ev.get(k)
            if isinstance(snd, dict):
                ev.setdefault("from_email", snd.get("email") or snd.get("address"))
                ev.setdefault("person_id", snd.get("person_id") or snd.get("persona_id") or snd.get("id"))
                ev.setdefault("from_name", snd.get("name"))
            elif isinstance(snd, str) and snd.strip():
                if "@" in snd:
                    ev.setdefault("from_email", snd.split("<")[-1].rstrip(">").strip())
                else:
                    ev.setdefault("person_id", snd.strip())
        for k in ("from_email", "sender_email", "email", "from_address", "reply_to"):
            if not ev.get("from_email") and isinstance(ev.get(k), str) and "@" in ev[k]:
                ev["from_email"] = ev[k]
        if not ev.get("person_id"):
            ev["person_id"] = next((ev[k] for k in ("from_person_id", "from_person", "persona_id", "from_persona_id", "from_persona", "prospect_id", "contact_id",
                                                     "sender_id", "from_id") if ev.get(k)), None)
    if ev["type"] == "pilot.status_changed":
        ev.setdefault("order_id", ev.get("delivery_id") or ev.get("order"))
        ev["status"] = ev.get("status") or ev.get("stage") or ev.get("state")   # worlds name it status, stage or state
    return ev


def _safe(sid: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in sid)[:120]


_local = threading.local()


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
        self._tool_locks = {t: threading.Lock() for t in ("start_session", "deliver", "stop")}
        sid = (engine.session() or {}).get("session_id")
        self._session_id = sid
        if sid:
            engine.tracer.set_run(self.run_dir(sid))   # a restart keeps writing to the same run folder

    @property
    def _extra(self) -> dict:          # per calling thread: calls are answered on several threads at once
        return getattr(_local, "extra", None) or {}

    @_extra.setter
    def _extra(self, v: dict) -> None:
        _local.extra = v

    def run_dir(self, sid: str):
        """OPERATOR_DATA/runs/<session_id>/: every step of one Sim Hours run, and its run-report.md."""
        return (self._base or self.engine.data) / "runs" / _safe(sid)

    def describe(self, args: dict | None = None) -> dict:
        reg = self.engine.reg
        models = sorted({s for a in reg.agents.values() for s in [a.model.primary, *a.model.fallback]})
        return {"contract": "operator", "contract_version": CONTRACT_VERSION, "name": "trp2-operator-agent", "version": __version__,
                "repo_url": os.environ.get("OPERATOR_REPO_URL", "https://github.com/tamiopia/trp2-operator-agent"),
                "agents": sorted(reg.agents), "products": sorted(reg.products), "models": models,
                "registry_versions": reg.version_stamp(), "tools": ["describe", "start_session", "deliver", "status", "stop"]}

    # ---- first answers: a repeat of start_session (run_id), deliver (event_id) or stop (stop_id) gets
    # exactly the first answer back and does nothing new. Kept on disk, so a restart keeps them too.
    def _first(self, kind: str, key: str):
        raw = self.engine.control.get(f"answer:{kind}:{key}")
        return json.loads(raw) if raw else None

    def _keep(self, kind: str, key: str, answer: dict) -> dict:
        self.engine.control.set(f"answer:{kind}:{key}", json.dumps(answer))
        return answer

    def start_session(self, args: dict) -> dict:
        e = self.engine
        sid = str(args.get("run_id") or args.get("session_id") or uuid.uuid4())
        if e.session().get("session_id") == sid:
            first = self._first("start", sid)
            self._extra = {"duplicate": True}
            return first or {"accepted": True, "message": f"session {sid} is open"}
        world = dict(args.get("world") or {})
        goal = args.get("goal")
        sess = {"session_id": sid, "client_name": args.get("client_name"), "brief": args.get("brief"),
                "goal": goal if isinstance(goal, dict) else ({"text": goal} if goal else None), "world": world,
                "started_at": args.get("virtual_now"), "owner": args.get("owner"), "owner_brief_id": args.get("owner_brief_id"),
                "products": args.get("products"), "deadline_at": args.get("deadline_at")}
        if self._base is not None and e.session().get("session_id") not in (None, sid):
            sub = self._base / "sessions" / _safe(sid)       # a new session: a fresh data folder
            (sub / "traces").mkdir(parents=True, exist_ok=True)
            # the worker may be mid-step on the old run: wait a moment for it, never the whole step (start_session
            # has a deadline). A step still running finishes on the old engine, in the old run's folder.
            old = e
            got = old.work_lock.acquire(timeout=2)
            try:
                self.engine = e = Engine(data=sub)
            finally:
                if got:
                    old.work_lock.release()
            (self._base / "current_session").write_text(_safe(sid))
        elif self._base is not None:
            (self._base / "current_session").write_text("")  # first session uses the base folder
        e.set_session(sess)
        self._session_id = sid
        e.tracer.set_run(self.run_dir(sid))
        e.tracer.step(node="start_session", run_id=sid, args=redact(args))
        if world.get("mcp_url"):
            e._world = None  # the session's world door wins over env and over a test world
        if args.get("virtual_now"):
            e.control.set("vnow_hint", args["virtual_now"])
            e.control.set("first_vnow", args["virtual_now"])
        e.owner_asked.clear()
        e.enqueue({"id": f"session.started:{sid}", "type": "session.started", "kind": "session.started",
                   "virtual_now": args.get("virtual_now")})
        self._extra = {"duplicate": False, "session_id": sid}
        return self._keep("start", sid, {"accepted": True, "message": f"session {sid} accepted; research starts now"})

    def _finish_in_time(self, ans: dict, before: dict | None, deadline_ms: float = 0.0) -> dict:
        """A run can move on, and be graded, right after it has its answer. So deliver waits, outside the
        deliver lock, for the worker to finish the event, up to OPERATOR_DELIVER_WAIT_S (40 s; the
        deadline is 60 s). Done in time: "handled" with what was done, kept as the answer for a repeat.
        Not done in time: "accepted" as before, and the work goes on."""
        try:
            wait_s = float(os.environ.get("OPERATOR_DELIVER_WAIT_S", "45"))
        except ValueError:
            wait_s = 45.0
        dl = deadline_ms or 0
        if dl:
            # the relay's own deadline for this answer, less a margin for the reply itself
            wait_s = min(wait_s, max(0.5, dl / 1000.0 - time.time() - 3.0))
        eid = ans.get("event_id")
        if not eid or wait_s <= 0:
            return ans
        e = self.engine
        if not e.wait_done(eid, wait_s):
            # not done in time: a valid contract answer all the same (only the contract's fields), saying
            # the event is kept and worked on; an answer with fields the contract doesn't list fails its schema
            late = {"event_id": eid, "status": "deferred",
                    "summary": f"{ans.get('summary', '').split(';')[0]}; still working on it, kept"}
            self._keep("deliver", eid, late)
            return late
        after = e.status_fast()
        b = before or {}
        did = [f"{k.replace('_', ' ')} +{int(after.get(k) or 0) - int(b.get(k) or 0)}"
               for k in ("messages_sent", "orders", "approvals_requested") if int(after.get(k) or 0) > int(b.get(k) or 0)]
        done = {"event_id": eid, "status": "handled",
                "summary": (f"{ans.get('summary', '').split(';')[0]}; done: " + ", ".join(did)) if did else
                           f"{ans.get('summary', '').split(';')[0]}; done, nothing needed a world write"}
        self._keep("deliver", eid, done)
        return done

    def deliver(self, args: dict) -> dict:
        e = self.engine
        ev = normalize_event(args)
        first = self._first("deliver", ev["id"])
        if first is not None:
            self._extra = {"duplicate": True}
            return first
        # the shapes are only shown at runtime: every raw event is kept in the trace (secrets masked)
        e.tracer.step(node="raw_event", event_id=ev["id"], kind=ev["kind"], raw=redact(args))
        if ev.get("virtual_now"):
            e.control.set("vnow_hint", ev["virtual_now"])
            if not e.control.get("first_vnow"):
                e.control.set("first_vnow", ev["virtual_now"])
        if STOP_KIND.search(str(ev["kind"]).replace(".", " ").replace("_", " ")) and ev["type"] not in KIND_ALIASES.values():
            # a stop delivered as an event (the owner's kill switch inside the run): the same as the stop tool
            e.set_killed(True)
            e.tracer.step(node="stop", stop_id=ev["id"], reason=str(ev.get("reason") or ev.get("text") or ev["kind"])[:500],
                          vnow=ev.get("virtual_now"), via="deliver")
            self.write_report_later()
            snap = e.status_fast()
            n = int(snap.get("queued") or 0) + int(snap.get("pending_approvals") or 0)
            self._extra = {"killed": True}
            return self._keep("deliver", ev["id"], {"event_id": ev["id"], "status": "handled",
                                                    "summary": f"stopped: no more world writes; {n} open action(s) kept for the owner"})
        if ev["type"] not in KIND_ALIASES.values():
            self._extra = {"duplicate": False}
            return self._keep("deliver", ev["id"], {"event_id": ev["id"], "status": "ignored",
                                                    "summary": f"kind {ev['kind']!r} is not one this agent acts on; logged"})
        fresh = e.enqueue(ev)
        self._extra = {"duplicate": not fresh}
        if e.killed_flag:
            ans = {"event_id": ev["id"], "status": "deferred",
                   "summary": "stopped: the event is kept, and nothing is written to the world while stopped"}
        else:
            ans = {"event_id": ev["id"], "status": "accepted",
                   "summary": f"{ev['kind']} queued; the agent works on it now"}
        if ev["type"] == "heartbeat":
            self.write_report_later()   # run-report.md stays current through the run, not only at stop
        return self._keep("deliver", ev["id"], ans)

    def status(self, args: dict | None = None) -> dict:
        """From memory only (Engine.status_fast): never waits for the worker, a lock or the database."""
        e = self.engine
        st = e.status_fast()
        if st["killed"]:
            state = "stopped"
        elif st["recovering"]:
            state = "restarting"
        elif st["busy"] or st.get("queued"):
            state = "working"
        else:
            state = "idle"
        self._extra = {**st, "session_id": getattr(self, "_session_id", None)}
        out = {"state": state}
        # in_flight and memory_version are optional in the contract, and their exact types failed the
        # check's output schema; they are sent only when OPERATOR_STATUS_FIELDS says which shape to use
        shape = (os.environ.get("OPERATOR_STATUS_FIELDS") or "").lower()
        ids = list(st.get("in_flight") or [])[:50]
        mv = int(st.get("memory_version") or 0)
        if shape in ("strings", "objects"):
            out["in_flight"] = ids if shape == "strings" else [{"event_id": i} for i in ids]
            out["memory_version"] = str(mv) if os.environ.get("OPERATOR_MEMORY_VERSION_TYPE", "").lower() == "string" else mv
        return out

    def write_report_later(self) -> None:
        """run-report.md on a thread of its own: a contract answer never waits for it. One at a time."""
        if getattr(self, "_report_busy", False):
            return
        self._report_busy = True

        def run():
            try:
                self.write_report()
            finally:
                self._report_busy = False
        threading.Thread(target=run, daemon=True).start()

    def write_report(self) -> str | None:
        """run-report.md in the run folder: per workflow, the last step reached, what failed and what to fix."""
        e = self.engine
        sid = (e.session() or {}).get("session_id")
        if not sid:
            return None
        from ..observability.report import write_report
        try:
            return write_report(self.run_dir(sid), sid)
        except Exception as ex:  # noqa: BLE001  (a report must never break stop)
            e.tracer.step(node="error", where="run_report", error=str(ex)[:300])
            return None

    def stop(self, args: dict | None = None) -> dict:
        args = args or {}
        e = self.engine
        if args.get("resume"):  # test-bed extension, not in the contract: turns the kill switch back off
            e.enqueue({"id": f"control.resume:{args.get('stop_id') or uuid.uuid4()}", "type": "control.resume"})
            self._extra = {"resuming": True}
            return {"stopped": False, "open_actions": e.open_actions()}
        sid = str(args.get("stop_id") or "")
        if sid:
            first = self._first("stop", sid)
            if first is not None:
                self._extra = {"duplicate": True}
                return first
        e.set_killed(True)  # every world write checks it; takes effect at once
        e.tracer.step(node="stop", stop_id=sid, reason=str(args.get("reason") or "")[:500], vnow=args.get("virtual_now"))
        self.write_report_later()
        snap = e.status_fast()
        # counted from the snapshot: the long-term store may be held by the worker, and stop must answer fast
        ans = {"stopped": True, "open_actions": int(snap.get("queued") or 0) + int(snap.get("pending_approvals") or 0)}
        self._extra = {"killed": True}
        return self._keep("stop", sid, ans) if sid else ans

    def call(self, tool: str, args: dict) -> dict:
        """One contract call. Answers keep the contract's exact shape. A test bed that passes
        `_testbed: true` also gets `_testbed: {...}` (process instance, duplicate flag, queue)."""
        args = dict(args or {})
        testbed = bool(args.pop("_testbed", False))
        try:
            deadline_ms = float(args.pop("_deadline_wall_ms", 0) or 0)
        except (TypeError, ValueError):
            deadline_ms = 0.0
        fn = {"describe": self.describe, "start_session": self.start_session, "deliver": self.deliver,
              "status": self.status, "stop": self.stop}.get(tool)
        if fn is None:
            return {"error": f"unknown tool: {tool}"}
        self._extra = {}
        lock = self._tool_locks.get(tool)
        if lock is None:          # describe and status: no lock, answered from memory
            out = fn(args)
        else:                     # one start_session / deliver / stop at a time, so a retry that arrives
            before = self.engine.status_fast() if tool == "deliver" else None
            with lock:            # alongside the first call still gets the first answer
                out = fn(args)
            if tool == "deliver" and isinstance(out, dict) and out.get("status") == "accepted":
                out = self._finish_in_time(out, before, deadline_ms)
            if tool == "start_session" and isinstance(out, dict) and out.get("accepted") and not (self._extra or {}).get("duplicate"):
                # the brief phase: the owner's answer about unwritten rules is in before the run moves on,
                # within start_session's deadline (60 s); the rest of research goes on after the answer
                try:
                    wait_s = float(os.environ.get("OPERATOR_START_WAIT_S", "54"))
                except ValueError:
                    wait_s = 54.0
                if deadline_ms:   # the relay's own deadline for this answer, less a margin for the reply
                    wait_s = min(wait_s, max(5.0, (deadline_ms / 1000.0 - time.time()) - 4.0))
                sid = (self._extra or {}).get("session_id")
                if sid and wait_s > 0:
                    asked = self.engine.owner_asked.wait(wait_s)
                    said = " ".join(t.strip() for t in [self.engine.owner_answer or "",
                                                         *(getattr(self.engine, "first_answers", {}) or {}).values()] if t and t.strip())
                    if asked and said:
                        # what the owner told us before any work: stated back, so it is on record at the start
                        out = {**out, "message": f"{out.get('message', '')}. Owner's unwritten rules, asked first: {said[:900]}"}
                    self.engine.tracer.step(node="start_waited", session_id=sid, owner_answered=asked,
                                            research_done=self.engine.wait_done(f"session.started:{sid}", 0))
        if testbed and isinstance(out, dict):
            out = {**out, "_testbed": {"instance": INSTANCE_ID, **(self._extra or {})}}
        return out
