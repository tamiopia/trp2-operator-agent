"""A small MCP client (JSON-RPC over streamable HTTP) and the world adapter built on it.

The tool names the world uses are mapped in tools-map.json. The real Sim Hours operator contract
page lists the world's tool names: set them there, and no agent code changes.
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
        self.initialize()
        out = self._post({"jsonrpc": "2.0", "id": next(self.ids), "method": "tools/list", "params": {}})
        return [t["name"] for t in (out or {}).get("result", {}).get("tools", [])]


class McpWorld(World):
    def __init__(self, url: str, token: str | None = None, tools_map: dict | None = None):
        self.c = McpClient(url, token)
        self.m = tools_map or json.loads(MAP_PATH.read_text())["tools"]

    def _call(self, logical: str, args: dict):
        return self.c.call(self.m.get(logical, logical), args)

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


def world_from_env_or_session(session: dict | None) -> World:
    """The session's world block wins (start_session hands it over); env is the fallback."""
    w = (session or {}).get("world") or {}
    url = w.get("mcp_url") or os.environ.get("SIMHOURS_TOOLS_MCP_URL")
    token = w.get("token") if w.get("token") not in (None, "", "<in env>") else None
    # after a restart the session's token is gone from memory: the relay key also opens the world door
    token = token or os.environ.get("SIMHOURS_WORLD_TOKEN") or os.environ.get("SIMHOURS_RELAY_KEY")
    if not url:
        raise RuntimeError("no world URL: start_session gave none and SIMHOURS_TOOLS_MCP_URL is not set")
    return McpWorld(url, token)
