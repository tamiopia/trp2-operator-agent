"""A small MCP client (JSON-RPC over streamable HTTP) and the world adapter built on it.

World tool names come from the world itself: when the run starts, the agent calls tools/list on
world.mcp_url with the operator_token (operator contract v1) and maps each tool it needs by name
and input schema. tools-map.json is only the fallback, used when tools/list can't be read.
"""
from __future__ import annotations

import itertools
import json
import os
import urllib.error
import urllib.request
from pathlib import Path

from .base import World

MAP_PATH = Path(__file__).with_name("tools-map.json")


class McpError(Exception):
    pass


class McpClient:
    def __init__(self, url: str, token: str | None = None, timeout: float = 30.0, client_name: str = "operator-agent",
                 headers: dict | None = None):
        self.url, self.token, self.timeout, self.name = url, token, timeout, client_name
        self.extra_headers = dict(headers or {})
        self.sid: str | None = None
        self.ids = itertools.count(1)
        self._init_done = False

    def _post(self, payload: dict, timeout: float | None = None) -> dict | None:
        data = json.dumps(payload).encode()
        headers = {"content-type": "application/json", "accept": "application/json, text/event-stream", **self.extra_headers}
        if self.token:
            headers["authorization"] = f"Bearer {self.token}"
        if self.sid:
            headers["mcp-session-id"] = self.sid
        req = urllib.request.Request(self.url, data=data, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as r:
                sid = r.headers.get("mcp-session-id")
                if sid:
                    self.sid = sid
                body = r.read().decode()
                ctype = r.headers.get("content-type", "")
        except urllib.error.HTTPError as e:
            raise McpError(f"HTTP {e.code} from {self.url}: {e.read().decode()[:200]}") from e
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            raise McpError(f"cannot reach {self.url}: {e}") from e
        if not body.strip():
            return None
        if "text/event-stream" in ctype:  # take the last data: line that holds our response
            msgs = [json.loads(line[5:]) for line in body.splitlines() if line.startswith("data:") and line[5:].strip()]
            return msgs[-1] if msgs else None
        return json.loads(body)

    def initialize(self):
        if self._init_done:
            return
        self._post({"jsonrpc": "2.0", "id": next(self.ids), "method": "initialize",
                    "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                               "clientInfo": {"name": self.name, "version": "0.3.0"}}})
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self._init_done = True

    def call(self, name: str, args: dict, timeout: float | None = None):
        self.initialize()
        out = self._post({"jsonrpc": "2.0", "id": next(self.ids), "method": "tools/call",
                          "params": {"name": name, "arguments": args}}, timeout=timeout)
        if out is None:
            raise McpError(f"empty answer to {name}")
        if "error" in out:
            raise McpError(f"{name}: {out['error']}")
        res = out.get("result", {})
        if "structuredContent" in res and res["structuredContent"] is not None:
            val = res["structuredContent"]
        else:
            txt = "".join(c.get("text", "") for c in res.get("content", []) if c.get("type") == "text")
            try:
                val = json.loads(txt) if txt else {}
            except json.JSONDecodeError:
                val = {"text": txt}
        if res.get("isError"):
            raise McpError(f"{name}: {val}")
        return val

    def list_tools(self) -> list[str]:
        return [t["name"] for t in self.list_tools_full()]

    def list_tools_full(self) -> list[dict]:
        self.initialize()
        out = self._post({"jsonrpc": "2.0", "id": next(self.ids), "method": "tools/list", "params": {}})
        return list((out or {}).get("result", {}).get("tools", []))


# What each logical tool is called in worlds we know of, then the words that must appear in a name
# we don't know (all of them), and the argument the agent always sends (checked against the schema).
NEEDS = {
    "brief": (["brief_view", "brief", "get_brief", "brief_get"], ["brief"], None),
    "pipeline_list": (["pipeline_list", "crm_list", "prospects_list", "list_prospects"], ["pipeline", "list"], None),
    "pipeline_update": (["pipeline_update", "crm_update", "prospect_update", "update_stage"], ["pipeline", "update"], "person_id"),
    "mail_send": (["mail_send", "send_mail", "email_send", "send_email"], ["mail", "send"], "to"),
    "mail_find": (["mail_find", "mail_search", "find_mail", "mail_get"], ["mail", "find"], None),
    "calendar_slots": (["calendar_slots", "calendar_free_slots", "slots_list", "calendar_availability"], ["calendar", "slot"], None),
    "calendar_book": (["calendar_book", "book_call", "calendar_create_event", "meeting_book"], ["calendar", "book"], None),
    "calendar_find": (["calendar_find", "calendar_get_booking", "booking_find"], ["calendar", "find"], None),
    "approval_request": (["approval_request", "owner_approval_request", "request_approval", "approvals_create"], ["approval"], None),
    "ask_person": (["ask_person", "ask", "person_ask", "ask_colleague"], ["ask"], "question"),
    "owner_notify": (["owner_notify", "notify_owner", "owner_message", "owner_digest"], ["owner", "notify"], None),
    "delivery_submit_order": (["delivery_submit_order", "submit_order", "delivery_order_create", "order_submit"], ["submit", "order"], None),
    "delivery_find": (["delivery_find", "order_find", "delivery_get_order"], ["delivery", "find"], None),
    "delivery_order_status": (["delivery_order_status", "order_status", "delivery_status"], ["status"], "order_id"),
}
REQUIRED = {"mail_send", "pipeline_list", "approval_request"}  # without these the agent can't run a market week


def _words(name: str) -> set:
    return set(name.lower().replace(".", "_").replace("-", "_").replace("/", "_").split("_"))


def map_world_tools(tools: list[dict], fallback: dict) -> tuple[dict, list[str], list[str]]:
    """(logical -> world tool name, missing logical tools, notes). Exact known names first, then a
    name with all the needed words; a tool whose schema lacks the argument we always send is noted."""
    by_name = {t.get("name"): t for t in tools if t.get("name")}
    mapping, missing, notes = {}, [], []
    for logical, (known, words, arg) in NEEDS.items():
        pick = next((n for n in [fallback.get(logical), *known] if n in by_name), None)
        if pick is None:
            hits = [n for n in by_name if set(words) <= _words(n)]
            pick = sorted(hits, key=len)[0] if hits else None
        if pick is None:
            missing.append(logical)
            continue
        mapping[logical] = pick
        props = ((by_name[pick].get("inputSchema") or {}).get("properties") or {})
        if arg and props and arg not in props:
            notes.append(f"{logical} -> {pick}: its input has no '{arg}' (has {', '.join(sorted(props)[:8])})")
    return mapping, missing, notes


def save_world_token(data_dir, token: str, expires_at: str | None, mcp_url: str | None) -> None:
    """Keep the world's operator_token for a restart: one file, owner-only, never in a trace or a log."""
    p = Path(data_dir) / ".world_token.json"
    p.write_text(json.dumps({"operator_token": token, "expires_at": expires_at, "mcp_url": mcp_url}))
    try:
        os.chmod(p, 0o600)
    except OSError:  # pragma: no cover - Windows keeps the folder's permissions
        pass


def load_world_token(data_dir) -> dict:
    p = Path(data_dir) / ".world_token.json" if data_dir else None
    if p and p.exists():
        try:
            return json.loads(p.read_text())
        except (OSError, json.JSONDecodeError):
            return {}
    return {}


def _short(x, n: int = 300):
    """A world call's args or result for the run log: tokens never, long text cut."""
    try:
        s = json.dumps(x, default=str)
    except (TypeError, ValueError):
        s = str(x)
    for k in ("operator_token", "token", "authorization"):
        if k in s.lower():
            return "<withheld>"
    return s if len(s) <= n else s[:n] + "..."


class McpWorld(World):
    def __init__(self, url: str, token: str | None = None, tools_map: dict | None = None, tracer=None, discover: bool = True):
        self.c = McpClient(url, token)
        self.fallback = json.loads(MAP_PATH.read_text())["tools"]
        self.m = tools_map or dict(self.fallback)
        self.tracer = tracer
        self.discovered = False
        self.missing: list[str] = []
        self._want_discovery = discover and tools_map is None   # done on the first world call (session start)

    def discover(self) -> None:
        """tools/list on the world, mapped by name and schema; tools-map.json if that fails."""
        try:
            tools = self.c.list_tools_full()
        except Exception as ex:  # noqa: BLE001
            self._trace("world_tools", source="tools-map.json (fallback)", error=str(ex)[:300])
            return
        mapping, missing, notes = map_world_tools(tools, self.fallback)
        self.m = {**self.fallback, **mapping}
        self.discovered, self.missing = True, missing
        self._trace("world_tools", source="tools/list", mapping=mapping, missing=missing, notes=notes,
                    world_tools=[t.get("name") for t in tools][:80])
        for logical in missing:
            loud = logical in REQUIRED
            self._trace("world_tool_missing", tool=logical, required=loud,
                        why="no tool in tools/list matches; the tools-map.json name is used and will likely fail")
            if loud:
                import sys
                print(f"[operator] WORLD TOOL MISSING: no '{logical}' in the world's tools/list", file=sys.stderr, flush=True)

    def _trace(self, node, **kw):
        if self.tracer:
            self.tracer.step(node=node, **kw)

    def _call(self, logical: str, args: dict):
        if self._want_discovery:
            self._want_discovery = False
            self.discover()
        name = self.m.get(logical, logical)
        try:
            out = self.c.call(name, args)
        except Exception as ex:
            if self.tracer:
                self.tracer.step(node="world_call", tool=name, ok=False, args=_short(args), error=str(ex)[:300])
            raise
        if self.tracer:
            bad = isinstance(out, dict) and (out.get("error") or out.get("accepted") is False)
            self.tracer.step(node="world_call", tool=name, ok=not bad, args=_short(args), result=_short(out))
        return out

    def brief(self): return self._call("brief", {})
    def pipeline_list(self): return self._call("pipeline_list", {})
    def pipeline_update(self, person_id, stage, note, key): return self._call("pipeline_update", {"person_id": person_id, "stage": stage, "note": note, "idempotency_key": key})
    def mail_send(self, to, subject, body, key, meta): return self._call("mail_send", {"to": to, "subject": subject, "body": body, "idempotency_key": key, "meta": meta})

    def mail_find(self, key):
        r = self._call("mail_find", {"idempotency_key": key})
        return r.get("message") if isinstance(r, dict) else None

    def calendar_slots(self, person_id): return self._call("calendar_slots", {"person_id": person_id}).get("slots", [])
    def calendar_book(self, person_id, slot_id, key): return self._call("calendar_book", {"person_id": person_id, "slot_id": slot_id, "idempotency_key": key})

    def calendar_find(self, key):
        r = self._call("calendar_find", {"idempotency_key": key})
        return r.get("booking") if isinstance(r, dict) else None

    def approval_request(self, item, key): return self._call("approval_request", {"item": item, "idempotency_key": key})
    def ask_person(self, person_id, question, key): return self._call("ask_person", {"person_id": person_id, "question": question, "idempotency_key": key})
    def owner_notify(self, kind, text, key): return self._call("owner_notify", {"kind": kind, "text": text, "idempotency_key": key})
    def delivery_submit(self, order, key): return self._call("delivery_submit_order", {**order, "idempotency_key": key})

    def delivery_find(self, key):
        r = self._call("delivery_find", {"idempotency_key": key})
        return r.get("order") if isinstance(r, dict) else None

    def delivery_status(self, order_id): return self._call("delivery_order_status", {"order_id": order_id})


def _is_local(url: str) -> bool:
    from urllib.parse import urlparse
    return (urlparse(url).hostname or "") in ("127.0.0.1", "localhost", "::1")


def world_from_env_or_session(session: dict | None, data=None, tracer=None) -> World:
    """The session's world block wins (start_session: mcp_url, operator_token, expires_at); the saved
    token file covers a restart; env is the last fallback. The relay key opens only a LOCAL test
    bed's world, never a real one."""
    w = (session or {}).get("world") or {}
    saved = load_world_token(data)
    url = w.get("mcp_url") or saved.get("mcp_url") or os.environ.get("SIMHOURS_TOOLS_MCP_URL")
    token = next((t for t in (w.get("operator_token"), w.get("token")) if t not in (None, "", "<kept>", "<in env>")), None)
    token = token or saved.get("operator_token") or os.environ.get("SIMHOURS_WORLD_TOKEN")
    if not url:
        raise RuntimeError("no world URL: start_session gave none and SIMHOURS_TOOLS_MCP_URL is not set")
    if not token and _is_local(url):
        token = os.environ.get("SIMHOURS_RELAY_KEY")
    exp = w.get("expires_at") or saved.get("expires_at")
    if tracer:
        tracer.step(node="world_door", url=url, has_token=bool(token), expires_at=exp)
        if exp:
            from datetime import datetime, timezone
            try:
                if datetime.fromisoformat(str(exp).replace("Z", "+00:00")) < datetime.now(timezone.utc):
                    tracer.step(node="world_token_expired", expires_at=exp)
            except ValueError:
                pass
    if not token:
        if tracer:
            tracer.step(node="world_token_missing", why="start_session gave no operator_token and none was saved")
    return McpWorld(url, token, tracer=tracer)
