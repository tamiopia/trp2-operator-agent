"""A small MCP client (JSON-RPC over streamable HTTP) and the world adapter built on it.

World tool names come from the world itself: when the run starts, the agent calls tools/list on
world.mcp_url with the operator_token (operator contract v1) and maps each tool it needs by name
and input schema. tools-map.json is only the fallback, used when tools/list can't be read.
"""
from __future__ import annotations

import threading
import time
import itertools
import re
import json
import os
import urllib.error
import urllib.request
from pathlib import Path

from .base import World

MAP_PATH = Path(__file__).with_name("tools-map.json")


class McpError(Exception):
    pass


class NoChannel(McpError):
    """The world has no channel for this recipient: the message is not sent."""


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


# ---------------------------------------------------------------------------- tool mapping
# Each logical need the agent has, and how to recognise the world's tool for it from tools/list.
# Nothing here names one world. A need is found by:
#   known   exact names (the local test bed's); a tool found this way gets the old argument shapes
#   groups  word groups: every group must match a word of the tool's name (best) or description
#   mode    "read" or "write": a read need never gets a write tool, and the other way round
#   props   input fields that make a tool a better fit; need_props: at least one must be present
#   avoid   words that make a tool a worse fit
NEEDS: dict[str, dict] = {
    "brief": dict(known=["brief_view", "brief", "get_brief", "brief_get"], mode="read",
                  groups=[{"brief", "policy", "page", "doc", "handbook"}, {"list", "view", "all", "index"}]),
    "brief_page": dict(known=[], mode="read", groups=[{"brief", "policy", "page", "doc"}, {"read", "get", "page"}],
                       props={"page_id", "id", "doc_id"}, need_props={"page_id", "doc_id", "id"}),
    "pipeline_list": dict(known=["pipeline_list", "crm_list", "prospects_list", "list_prospects"], mode="read",
                          groups=[{"lead", "pipeline", "prospect", "contact", "crm"}, {"list", "all", "search"}],
                          avoid={"booking", "slot", "order", "approval"}),
    "lead_get": dict(known=[], mode="read", groups=[{"lead", "prospect", "contact"}, {"get", "read", "view"}],
                     props={"lead_id", "prospect_id", "contact_id"}, need_props={"lead_id", "prospect_id", "contact_id", "person_id"},
                     avoid={"order", "booking"}),
    "pipeline_update": dict(known=["pipeline_update", "crm_update", "prospect_update", "update_stage"], mode="write",
                            groups=[{"lead", "pipeline", "prospect", "stage", "contact"}, {"update", "upsert", "set", "move", "stage"}],
                            props={"stage", "lead_id", "person_id"}, need_props={"stage", "status"}, avoid={"order", "delivery"}),
    "mail_send": dict(known=["mail_send", "send_mail", "email_send", "send_email"], mode="write",
                      groups=[{"mail", "email", "message", "outreach", "outbound", "dm", "inmail", "linkedin"},
                              {"send", "post", "deliver", "dispatch", "compose", "reply", "outreach", "outbound"}],
                      props={"to", "recipient", "email", "person_id", "lead_id", "subject", "body"},
                      need_props={"to", "recipient", "email", "person_id", "lead_id", "contact_id", "prospect_id", "recipients"},
                      prefer={"mail", "email"}, avoid={"approval", "youtube", "instagram", "tweet", "publish", "x", "public"}),
    "mail_find": dict(known=["mail_find", "mail_search", "find_mail", "mail_get"], mode="read",
                      groups=[{"mail", "email", "message", "outbound"}, {"find", "search", "get", "lookup"}],
                      need_props={"idempotency_key", "key", "message_id"}),
    "calendar_slots": dict(known=["calendar_slots", "calendar_free_slots", "slots_list", "calendar_availability"], mode="read",
                           groups=[{"slot", "availability", "free", "open"}], avoid={"booking", "book"}),
    "calendar_book": dict(known=["calendar_book", "book_call", "calendar_create_event", "meeting_book"], mode="write",
                          groups=[{"book", "booking", "schedule", "meeting", "call"}], props={"slot", "slot_id", "lead_id", "attendees"},
                          avoid={"list", "cancel"}),
    "calendar_find": dict(known=["calendar_find", "calendar_get_booking", "booking_find"], mode="read",
                          groups=[{"booking", "calendar"}, {"find", "lookup"}], need_props={"idempotency_key", "key"}),
    "bookings_list": dict(known=[], mode="read", groups=[{"booking"}, {"list", "all"}]),
    "approval_request": dict(known=["approval_request", "owner_approval_request", "request_approval", "approvals_create"], mode="write",
                             groups=[{"approval", "approve", "approver"}, {"request", "ask", "create", "submit"}],
                             props={"amount", "subject", "reason", "channel"}, avoid={"record", "mirror", "ledger", "discount"}),
    "approval_get": dict(known=[], mode="read", groups=[{"approval"}, {"get", "read", "status", "find"}], props={"approval_id"},
                         need_props={"approval_id", "id"}),
    "approval_record": dict(known=[], mode="write", groups=[{"approval"}, {"record", "mirror", "log", "ledger"}],
                            props={"approval_id", "status"}, need_props={"approval_id"}),
    "ask_person": dict(known=["ask_person", "ask", "person_ask", "ask_colleague"], mode="write",
                       groups=[{"ask", "question"}, {"person", "colleague", "expert", "people", "teammate"}], props={"question"}),
    "owner_notify": dict(known=["owner_notify", "notify_owner", "owner_message", "owner_digest"], mode="write",
                         groups=[{"post", "notify", "announce", "message", "chat", "digest"}],
                         props={"text", "channel", "message", "body"}, need_props={"text", "message", "body"},
                         prefer={"owner", "team", "channel", "post", "notify"},
                         avoid={"approval_request", "request", "mail", "email", "lead", "youtube", "instagram", "tweet", "publish"},
                         no_props={"to", "recipient", "email", "person_id", "lead_id"}),
    "delivery_submit_order": dict(known=["delivery_submit_order", "submit_order", "delivery_order_create", "order_submit"], mode="write",
                                  groups=[{"order"}, {"submit", "create", "place"}], props={"order_id", "request_text", "client_name"}),
    "delivery_validate": dict(known=[], mode="read", groups=[{"order"}, {"validate", "validation", "preflight", "check"}],
                              avoid={"status"}),
    "delivery_find": dict(known=["delivery_find", "order_find", "delivery_get_order"], mode="read",
                          groups=[{"order", "delivery"}, {"find", "lookup"}], need_props={"idempotency_key", "key"}),
    "delivery_order_status": dict(known=["delivery_order_status", "order_status", "delivery_status"], mode="read",
                                  groups=[{"order"}, {"get", "status", "read", "check"}], props={"order_id"}, need_props={"order_id"},
                                  avoid={"validate", "validation", "update", "submit"}),
    "delivery_status_record": dict(known=[], mode="write", groups=[{"order", "delivery"}, {"update", "record", "set"}],
                                   props={"status", "order_id"}, need_props={"status"}, avoid={"submit", "lead"}),
    "opt_out_record": dict(known=[], mode="write", groups=[{"opt", "optout", "unsubscribe", "suppress", "suppression", "dnc"}],
                           props={"person_id", "reason"}),
    "quote_create": dict(known=[], mode="write", groups=[{"quote"}, {"create", "record", "make", "issue"}],
                         props={"price_cents", "lead_id", "approval_id"}),
    "discount_request": dict(known=[], mode="write", groups=[{"discount"}, {"request", "register", "ask"}],
                             props={"discount_pct", "lead_id"}),
    "owner_policy_apply": dict(known=[], mode="write", groups=[{"policy"}, {"apply", "update", "set"}]),
    "channel_list": dict(known=[], mode="read", groups=[{"channel"}, {"list", "all"}], avoid={"inbox", "metric"}),
    "channel_metrics": dict(known=[], mode="read", groups=[{"channel"}, {"metric", "traction", "stat", "roi", "performance"}]),
    "channel_inbox": dict(known=[], mode="read", groups=[{"channel", "mail", "message"}, {"inbox", "received", "incoming"}]),
    "inbound_record": dict(known=[], mode="write", groups=[{"inbound"}, {"record", "log", "contact", "message"}],
                           props={"person_id", "lead_id", "note"}),
}
REQUIRED = {"mail_send", "pipeline_list", "approval_request"}  # without these the agent can't run a market week

READ_VERBS = {"get", "list", "read", "find", "search", "view", "check", "validate", "lookup", "show", "describe", "status"}
WRITE_VERBS = {"create", "update", "upsert", "record", "submit", "send", "post", "book", "apply", "request", "set",
               "delete", "mark", "register", "cancel", "ask", "notify", "reply", "publish", "place"}
_STOP = {"a", "an", "the", "of", "to", "for", "and", "or", "with", "by", "on", "in", "one", "all", "its", "from", "e", "g"}


def _stem(w: str) -> str:
    if len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us")):
        return w[:-1]
    return w


def _words(text: str) -> set:
    import re
    return {_stem(w) for w in re.split(r"[^a-z0-9]+", (text or "").lower()) if w and w not in _STOP}


def _props(tool: dict) -> dict:
    return ((tool.get("inputSchema") or tool.get("input_schema") or {}).get("properties") or {})


def tool_destructive(tool: dict) -> bool | None:
    """True when the world marks a tool as a destructive write (annotations or its effect tag), False
    when it says the tool is not, None when it says nothing."""
    ann = tool.get("annotations") or {}
    if ann.get("destructiveHint") is not None:
        return bool(ann.get("destructiveHint"))
    hint = str(ann.get("kind") or ann.get("effect") or ann.get("safety") or tool.get("effect") or
               tool.get("kind") or tool.get("safety_tag") or "").lower()
    if hint:
        return hint == "destructive"
    return None


def tool_mode(tool: dict) -> str:
    """'read', 'write' or '' for a tools/list entry: its annotations first, then its name's verb."""
    ann = tool.get("annotations") or {}
    if ann.get("readOnlyHint") is True:
        return "read"
    if ann.get("readOnlyHint") is False or ann.get("destructiveHint") is True:
        return "write"
    hint = str(ann.get("kind") or ann.get("effect") or tool.get("effect") or tool.get("kind") or "").lower()
    if hint in ("read", "readonly", "read_only"):
        return "read"
    if hint in ("reversible", "destructive", "needs_review", "write"):
        return "write"
    nw = _words(tool.get("name", ""))
    if nw & WRITE_VERBS and not (nw & READ_VERBS):
        return "write"
    if nw & READ_VERBS and not (nw & WRITE_VERBS):
        return "read"
    words = _words_list(tool.get("description") or "")
    first = words[0] if words else ""
    if first in READ_VERBS:
        return "read"
    if first in WRITE_VERBS:
        return "write"
    dw = set(words[:6])
    return "write" if dw & WRITE_VERBS else ("read" if dw & READ_VERBS else "")


def _words_list(text: str) -> list:
    import re
    return [_stem(w) for w in re.split(r"[^a-z0-9]+", (text or "").lower()) if w]


def score_tool(need: dict, tool: dict) -> float | None:
    """How well a tool fits a need, or None when it can't serve it."""
    name_w = _words(tool.get("name", ""))
    desc_w = _words(tool.get("description") or "")
    props = set(_props(tool))
    mode = tool_mode(tool)
    if need.get("mode") and mode and mode != need["mode"]:
        return None                                     # never a write tool for a read need
    score = 0.0
    for g in need.get("groups", []):
        g = {_stem(w) for w in g}
        if g & name_w:
            score += 3
        elif g & desc_w:
            score += 1
        else:
            return None
    if need.get("need_props") and props and not (props & set(need["need_props"])):
        return None
    if need.get("no_props") and props & set(need["no_props"]):
        return None
    score += 1.5 * len(props & set(need.get("props", ())))
    score += 2 * len(name_w & {_stem(w) for w in need.get("prefer", ())})
    score -= 4 * len(name_w & {_stem(w) for w in need.get("avoid", ())})
    score -= 1 * len(desc_w & {_stem(w) for w in need.get("avoid", ())})
    if not mode:
        score -= 1
    return score


def map_world_tools(tools: list[dict], fallback: dict) -> tuple[dict, list[str], list[str]]:
    """(logical -> world tool name, missing logical tools, notes). Exact known names first (the
    local test bed), then the best fit by name, description, read/write and input schema. One world
    tool serves at most one need, so a write tool is never also picked for a read."""
    by_name = {t.get("name"): t for t in tools if t.get("name")}
    mapping, missing, notes = {}, [], []
    taken: set = set()
    for logical, need in NEEDS.items():
        pick = next((n for n in [fallback.get(logical), *need.get("known", [])] if n and n in by_name), None)
        if pick:
            mapping[logical] = pick
            taken.add(pick)
    scored = []
    for logical, need in NEEDS.items():
        if logical in mapping:
            continue
        for n, t in by_name.items():
            sc = score_tool(need, t)
            if sc is not None:
                scored.append((sc, -len(n), logical, n))
    for sc, _neg, logical, n in sorted(scored, reverse=True):   # best fits are placed first
        if logical in mapping or n in taken:
            continue
        mapping[logical] = n
        taken.add(n)
    for logical in NEEDS:
        if logical not in mapping:
            missing.append(logical)
    for logical, n in mapping.items():
        props = _props(by_name[n])
        req = (by_name[n].get("inputSchema") or {}).get("required") or []
        notes.append(f"{logical} -> {n}({', '.join(sorted(props)) if props else ''})" + (f" required {req}" if req else ""))
    return mapping, missing, notes


# ---------------------------------------------------------------------------- argument fitting
ALIASES = [
    {"lead_id", "lead", "prospect_id"},
    {"person_id", "contact_id", "person", "prospect_person_id", "persona_id"},
    {"to", "recipient", "recipients", "email", "address", "to_email"},
    {"body", "text", "message", "content", "message_text"},
    {"slot", "slot_id", "start", "time", "slot_start"},
    {"reason", "note", "notes", "why"},
    {"idempotency_key", "key", "request_id", "dedupe_key"},
    {"page_id", "doc_id"},
]


def fit_args(tool: dict | None, wanted: dict) -> dict:
    """The arguments a tool's input schema asks for, filled from what the agent has. A tool with no
    schema gets everything; a field the schema doesn't list is never sent (strict worlds reject it)."""
    props = _props(tool or {})
    if not props:
        return {k: v for k, v in wanted.items() if v is not None}
    out = {}
    for p, spec in props.items():
        val = wanted.get(p)
        if val is None:
            for grp in ALIASES:
                if p in grp:
                    val = next((wanted[a] for a in sorted(grp) if wanted.get(a) is not None), None)
                    break
        if val is None:
            continue
        out[p] = _coerce(val, spec or {}, p)
    return out


def _coerce(val, spec: dict, name: str):
    enum = spec.get("enum")
    if isinstance(enum, list) and enum and val not in enum:
        low = str(val).lower()
        val = next((e for e in enum if str(e).lower() == low), None) or \
            next((e for e in enum if low in str(e).lower() or str(e).lower() in low), None) or enum[0]
        return val
    t = spec.get("type")
    if isinstance(t, list):
        t = next((x for x in t if x != "null"), None)
    if t in ("integer", "number") and isinstance(val, str) and not re.fullmatch(r"\s*-?\d+(\.\d+)?\s*", val):
        m = re.search(r"\d+(?:\.\d+)?", val)        # "week-2" for a number field: its number
        val = m.group(0) if m else val
    try:
        if t == "integer" and not isinstance(val, bool):
            return int(round(float(val)))
        if t == "number" and not isinstance(val, bool):
            return float(val)
        if t == "array" and not isinstance(val, list):
            return [val]
        if t == "string" and not isinstance(val, str):
            return json.dumps(val) if isinstance(val, (dict, list)) else str(val)
        if t == "object" and not isinstance(val, dict):
            return {"value": val}
    except (TypeError, ValueError):
        return val
    return val


def _thin_lead(L: dict) -> bool:
    """A lead row worth reading in detail: it names no contact and not even its company (a row that
    already names the company and its size gives what the agent uses; each detail read is a slow round trip)."""
    if any(L.get(k) for k in ("email", "contact_email", "contacts", "people", "person_id", "contact")):
        return False
    return not (any(L.get(k) for k in ("company", "company_name", "client_name", "organization", "account", "name"))
                and any(L.get(k) for k in ("size", "company_size", "employees", "team_size", "headcount")))


def wants_cents(tool: dict | None, field: str) -> bool:
    """True when a money field is in cents (its name or description says so)."""
    spec = _props(tool or {}).get(field) or {}
    return "cent" in field.lower() or "cent" in str(spec.get("description", "")).lower()


# order fields only a CRM-style world takes; the test bed and a Factory v1 harness get the plain order
WORLD_ORDER_EXTRAS = {"lead_id", "person_id", "start_week", "approval_id", "price_cents", "world_product_id"}

_NOCODE = (lambda: None).__code__
RETRYABLE = ("service_unavailable", "unavailable", "http 503", "http 502", "http 504", "timed out", "temporarily")


def _items(raw, *keys, depth: int = 0):
    """The list inside a world answer: the answer itself, its named or first list-valued field, a
    dict of records keyed by id, or the same one level down ({"result": {"leads": [...]}})."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            return []
    if isinstance(raw, list):
        return raw
    if not isinstance(raw, dict):
        return []
    for k in keys:
        v = raw.get(k)
        if isinstance(v, list):
            return v
        if isinstance(v, dict) and v and all(isinstance(x, dict) for x in v.values()):
            return [{"id": kk, **x} for kk, x in v.items()]       # {"L-1": {...}, "L-2": {...}}
    for v in raw.values():
        if isinstance(v, list) and (not v or isinstance(v[0], dict)):
            return v
    if depth < 2:
        for v in raw.values():
            if isinstance(v, (dict, str)):
                got = _items(v, *keys, depth=depth + 1)
                if got:
                    return got
    return []


def _first(d: dict, *keys):
    for k in keys:
        if isinstance(d, dict) and d.get(k) not in (None, ""):
            return d[k]
    return None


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


def _short(x, n: int = 3000):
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
    """The world's tools, found from tools/list. A tool found by its test-bed name gets the test bed's
    argument shapes; any other tool gets arguments fitted to its input schema (lead_id, person_id,
    price_cents, idempotency_key ...). The agent's code calls the same methods either way."""

    def __init__(self, url: str, token: str | None = None, tools_map: dict | None = None, tracer=None, discover: bool = True,
                 client=None):
        self.c = client or McpClient(url, token)
        self.fallback = json.loads(MAP_PATH.read_text())["tools"]
        self.m = tools_map or dict(self.fallback)
        self.tracer = tracer
        self.discovered = False
        self.missing: list[str] = []
        self.tools: dict[str, dict] = {}        # world tool name -> its tools/list entry
        self.legacy: set = set(self.m) if tools_map else set()   # logical needs that use the test bed's shapes
        self.people: dict[str, dict] = {}       # person id -> {lead_id, email, name, company}
        self.session: dict = {}                 # start_session fields the adapter needs (owner, products)
        self.retry_sleep = 0.5
        self.owner_id = None                    # the owner's id as the world names it (from its calendar)
        self.world_evidence: set = set()        # evidence ids the world's own pages name (claims cite only these)
        self.brief_text = ""                    # the world's policy pages, for channel names and evidence ids
        self.person_lookup = None               # set by the engine: its own card for a person (inbound mail)
        self._want_discovery = discover and tools_map is None   # done on the first world call (session start)

    # ------------------------------------------------------------------ discovery
    def discover(self) -> None:
        """tools/list on the world, mapped by name, description, read/write and schema; tools-map.json if that fails."""
        try:
            tools = self.c.list_tools_full()
        except Exception as ex:  # noqa: BLE001
            self._trace("world_tools", source="tools-map.json (fallback)", error=str(ex)[:300])
            self.legacy = set(self.m)
            return
        self.tools = {t.get("name"): t for t in tools if t.get("name")}
        mapping, missing, notes = map_world_tools(tools, self.fallback)
        self.m = mapping
        self.legacy = {lg for lg, n in mapping.items() if n == self.fallback.get(lg) or n in NEEDS[lg].get("known", [])}
        self.discovered, self.missing = True, missing
        unused = sorted(set(self.tools) - set(mapping.values()))
        self._trace("world_tools", source="tools/list", mapping=mapping, missing=missing, notes=notes,
                    unused=unused, world_tools=list(self.tools)[:120])
        say = lambda m: print(f"[operator] {m}", flush=True)  # noqa: E731 - goes to agent.log
        say(f"world tools: {len(self.tools)} listed, {len(mapping)} mapped")
        for n in notes:
            say(f"  {n}")
        if unused:
            say(f"  not used: {', '.join(unused)}")
        for logical in missing:
            loud = logical in REQUIRED
            self._trace("world_tool_missing", tool=logical, required=loud, why="no tool in tools/list fits this need")
            if loud:
                import sys
                print(f"[operator] WORLD TOOL MISSING: nothing in the world's tools/list fits '{logical}'", file=sys.stderr, flush=True)

    def money_in_cents(self) -> bool:
        """True when the world's own money fields are in cents (any tool has a *_cents field), so a
        bare amount it asks for is read the same way."""
        self._ensure()
        return any(k.lower().endswith("_cents") for t in self.tools.values() for k in _props(t))

    def has(self, logical: str) -> bool:
        self._ensure()
        return logical in self.m and (not self.discovered or self.m[logical] in self.tools)

    def _ensure(self):
        if self._want_discovery:
            self._want_discovery = False
            self.discover()

    def _trace(self, node, **kw):
        if self.tracer:
            self.tracer.step(node=node, **kw)

    def _tool(self, logical: str) -> dict | None:
        return self.tools.get(self.m.get(logical, ""))

    def _call(self, logical: str, args: dict):
        self._ensure()
        name = self.m.get(logical, logical)
        tries = 3
        for i in range(tries):
            try:
                # a question to a person waits for their answer, behind any other question the world is on
                out = self.c.call(name, args, timeout=float(os.environ.get("OPERATOR_ASK_TIMEOUT_S", "90"))) \
                    if logical == "ask_person" and "timeout" in getattr(self.c.call, "__code__", _NOCODE).co_varnames \
                    else self.c.call(name, args)
            except Exception as ex:
                retry = i < tries - 1 and any(r in str(ex).lower() for r in RETRYABLE)
                if self.tracer:
                    self.tracer.step(node="world_call", tool=name, ok=False, args=_short(args), error=str(ex)[:300], retry=retry)
                if retry:   # an outage: the same call with the same idempotency_key is safe to repeat
                    import time
                    time.sleep(self.retry_sleep * (2 ** i))
                    continue
                raise
            out = unwrap(out)
            bad = isinstance(out, dict) and (out.get("error") or out.get("accepted") is False or out.get("ok") is False)
            if bad and i < tries - 1 and any(r in json.dumps(out, default=str).lower() for r in RETRYABLE[:2]):
                self._trace("world_call", tool=name, ok=False, args=_short(args), result=_short(out), retry=True)
                import time
                time.sleep(self.retry_sleep * (2 ** i))
                continue
            if self.tracer:
                self.tracer.step(node="world_call", tool=name, ok=not bad, args=_short(args), result=_short(out))
            return out
        return out  # pragma: no cover

    def _fit(self, logical: str, wanted: dict) -> dict:
        args = fit_args(self._tool(logical), wanted)
        req = (self._tool(logical) or {}).get("inputSchema", {}).get("required") or []
        lack = [r for r in req if r not in args]
        if lack:
            self._trace("world_args_missing", tool=self.m.get(logical), need=logical, missing=lack)
        return args

    def _do(self, logical: str, legacy_args: dict, wanted: dict):
        self._ensure()
        if logical in self.legacy:
            props = _props(self._tool(logical) or {})
            if props and not set(legacy_args) <= set(props):
                # a familiar name with other field names (ask_person(persona_id, ...)): fit to its schema
                return self._call(logical, self._fit(logical, {**wanted, **legacy_args}))
            return self._call(logical, legacy_args)
        return self._call(logical, self._fit(logical, wanted))

    # ------------------------------------------------------------------ who is who
    def _person(self, person_id: str) -> dict:
        if person_id not in self.people and self.person_lookup:
            row = self.person_lookup(person_id) or {}
            if row.get("email") or row.get("lead_id"):
                return {"lead_id": row.get("lead_id"), "email": row.get("email"), "name": row.get("name"),
                        "company": row.get("company_name"), "world_id": row.get("world_person_id")}
        if person_id not in self.people and self.has("pipeline_list") and "pipeline_list" not in self.legacy \
                and time.time() - self.__dict__.get("_pl_at", 0) > 120:
            # someone we don't know (an owner's person, a new writer): the lead list is read again, but
            # at most every two minutes, since each read is a slow round trip
            self._pl_at = time.time()
            try:
                self.pipeline_list()
            except Exception:  # noqa: BLE001
                pass
        return self.people.get(person_id) or {}

    def lead_of(self, person_id: str) -> str:
        return self._person(person_id).get("lead_id") or person_id

    def _who(self, person_id: str) -> dict:
        p = self._person(person_id)
        email = p.get("email")
        person_id = p.get("world_id") or person_id     # the world's own id for someone we keyed differently
        return {"person_id": person_id, "lead_id": p.get("lead_id") or person_id, "email": email,
                "to": email or person_id, "recipient": email or person_id, "contact_id": person_id,
                "attendees": [email or person_id], "client_name": p.get("company"), "name": p.get("name")}

    # ------------------------------------------------------------------ the world, by need
    def brief(self):
        r = self._do("brief", {}, {})
        if not self.has("brief_page"):
            return r
        pages = []
        for it in _items(r, "pages", "items", "results")[:12]:
            pid = _first(it, "page_id", "id", "doc_id") if isinstance(it, dict) else it
            if not pid:
                continue
            try:
                page = self._call("brief_page", self._fit("brief_page", {"page_id": pid, "id": pid, "doc_id": pid}))
            except Exception as ex:  # noqa: BLE001
                page = {"error": str(ex)[:200]}
            txt = json.dumps(page, default=str)
            self.brief_text += "\n" + txt
            self._trace("policy_page", page_id=pid, text=txt[:8000])
            self.world_evidence |= set(re.findall(r"\bev-[a-z0-9][a-z0-9-]*", txt))
            pages.append({"id": pid, "title": _first(it, "title", "name") if isinstance(it, dict) else None,
                          "updated": _first(it, "updated_at", "updated", "last_updated") if isinstance(it, dict) else None,
                          "page": page})
        return {"pages": pages}

    def pipeline_list(self):
        raw = self._do("pipeline_list", {}, {})
        if "pipeline_list" in self.legacy or (isinstance(raw, dict) and "people" in raw):
            for p in (raw or {}).get("people", []) if isinstance(raw, dict) else []:
                self.people.setdefault(p["id"], {"lead_id": p.get("lead_id"), "email": p.get("email"), "name": p.get("name")})
            return raw
        return self._normalize_leads(raw)

    def lead_info(self, lead_id: str) -> dict:
        """One lead's own record (company, size), from the cache or one read."""
        cache = self.__dict__.setdefault("_lead_cache", {})
        if lead_id in cache:
            return cache[lead_id]
        if not self.has("lead_get"):
            return {}
        try:
            d = self._call("lead_get", self._fit("lead_get", {"lead_id": lead_id, "id": lead_id}))
        except Exception:  # noqa: BLE001
            return {}
        d = d.get("lead", d) if isinstance(d, dict) else {}
        if d.get("stage") is not None or d.get("status") is not None:
            self._note_stage(lead_id, d.get("stage") or d.get("status"))
        cache[lead_id] = {k: v for k, v in d.items() if k not in ("stage", "status", "updated_min")}
        return cache[lead_id]

    def _prefetch_leads(self, leads: list) -> None:
        """Lead details read all at once (a slow world answers each in seconds): each thin lead not yet
        cached is fetched on its own thread, and the answers go into the lead cache."""
        cache = self.__dict__.setdefault("_lead_cache", {})
        todo = []
        for n, L in enumerate(leads):
            if not isinstance(L, dict):
                continue
            lid = str(_first(L, "lead_id", "id", "prospect_id") or f"lead-{n}")
            thin = _thin_lead(L)
            if thin and lid not in cache:
                todo.append(lid)
        if len(todo) < 2 or not self.has("lead_get"):
            return
        from concurrent.futures import ThreadPoolExecutor

        def one(lid):
            try:
                d = self._call("lead_get", self._fit("lead_get", {"lead_id": lid, "id": lid}))
                return lid, (d.get("lead", d) if isinstance(d, dict) else {}), None
            except Exception as ex:  # noqa: BLE001
                return lid, None, ex
        with ThreadPoolExecutor(max_workers=min(6, len(todo))) as pool:
            for lid, d, ex in pool.map(one, todo):
                if ex is not None:
                    self._trace("world_error", tool=self.m.get("lead_get"), error=str(ex)[:200])
                elif isinstance(d, dict):
                    cache[lid] = {k: v for k, v in d.items() if k not in ("stage", "status", "updated_min")}

    def _normalize_leads(self, raw) -> dict:
        """A lead list (any common shape) -> the agent's {companies, people}: one company per lead, its
        contacts as people (or the lead itself as one person when it lists none)."""
        companies, people = [], []
        leads = _items(raw, "leads", "items", "results", "data", "prospects")
        self._prefetch_leads(leads[:80])
        for n, L in enumerate(leads[:200]):
            if not isinstance(L, dict):
                L = {"lead_id": str(L)}
            lid = str(_first(L, "lead_id", "id", "prospect_id") or f"lead-{n}")
            thin = _thin_lead(L)
            cache = self.__dict__.setdefault("_lead_cache", {})
            if thin and n < 80 and self.has("lead_get") and lid not in cache:
                try:
                    d = self._call("lead_get", self._fit("lead_get", {"lead_id": lid, "id": lid}))
                    d = d.get("lead", d) if isinstance(d, dict) else {}
                    cache[lid] = {k: v for k, v in d.items() if k not in ("stage", "status", "updated_min")}
                    L = {**d, **{k: v for k, v in L.items() if v is not None}}
                except Exception as ex:  # noqa: BLE001
                    self._trace("world_error", tool=self.m.get("lead_get"), error=str(ex)[:200])
            elif lid in cache:     # a lead read once: its details again, with the list's fresh stage
                L = {**cache[lid], **{k: v for k, v in L.items() if v is not None}}
            comp = L.get("company") if isinstance(L.get("company"), dict) else {}
            cname = _first(L, "company_name", "client_name", "organization", "account") or _first(comp, "name") or \
                (L.get("company") if isinstance(L.get("company"), str) else None) or _first(L, "name") or lid
            size = _first(L, "company_size", "size", "employees", "team_size", "headcount") or _first(comp, "size", "employees")
            stage = str(_first(L, "stage", "status") or "").lower()
            self._note_stage(lid, stage)
            tags = L.get("tags") or L.get("stack") or []
            companies.append({"id": lid, "name": cname, "size": size, "tags": tags if isinstance(tags, list) else [str(tags)],
                              "stage": stage, "lead_id": lid, "need": _first(L, "need", "notes", "summary")})
            contacts = [c for c in (L.get("contacts") or L.get("people") or []) if isinstance(c, dict)]
            if not contacts and isinstance(L.get("contact"), dict):
                contacts = [L["contact"]]
            placeholder = False
            if not contacts and not _first(L, "person_id", "contact_id", "email", "contact_email"):
                placeholder = True   # a lead with no named person: kept for its company, never written to cold
            if not contacts:
                contacts = [{"person_id": _first(L, "person_id", "contact_id") or lid,
                             "name": _first(L, "contact_name", "person_name", "name"),
                             "email": _first(L, "email", "contact_email"), "role": _first(L, "role", "title", "contact_role")}]
            for c in contacts:
                pid = re.sub(r"[^A-Za-z0-9_-]+", "_", str(_first(c, "person_id", "persona_id", "id", "contact_id") or lid)).strip("_")
                dnc = bool(c.get("opted_out") or L.get("opted_out") or c.get("do_not_contact") or stage in ("opted_out", "do_not_contact"))
                people.append({"id": pid, "name": _first(c, "name", "full_name") or cname, "role": _first(c, "role", "title"),
                               "company_id": lid, "email": _first(c, "email", "address"), "lead_id": lid, "do_not_contact": dnc,
                               "world_stage": stage, "placeholder": placeholder})
                self.people[pid] = {"lead_id": lid, "email": _first(c, "email", "address"), "name": _first(c, "name"), "company": cname}
        return {"companies": companies, "people": people, "owner_people": [], "source": self.m.get("pipeline_list")}

    EARLY_STAGES = {"", "new", "open", "lead", "untouched", "prospect", "none"}
    NEEDS_CONTACT = {"call_booked", "booked", "meeting_booked", "proposal", "proposed", "qualified", "pilot_ordered", "won"}

    def _note_stage(self, lead_id, stage) -> None:
        if lead_id and stage is not None:
            self.__dict__.setdefault("_lead_stage", {})[str(lead_id)] = str(stage).lower()

    def pipeline_update(self, person_id, stage, note, key, _depth=0):
        lead = self._who(person_id).get("lead_id") if self.has("pipeline_update") else None
        known = self.__dict__.get("_lead_stage", {}).get(str(lead)) if lead else None
        if _depth == 0 and str(stage).lower() in self.NEEDS_CONTACT and known in self.EARLY_STAGES:
            # a CRM keeps its stages in order: a lead that is still new is marked contacted first (the reply
            # just sent is that contact), so the move itself is never refused
            spec = _props(self._tool("pipeline_update") or {}).get("stage") or {}
            enum = [str(x) for x in spec.get("enum") or []]
            step = next((e for e in enum if e.lower().startswith("contact")), None) if enum else "contacted"
            if step:
                self.pipeline_update(person_id, step, f"{note or 'replied to them'} (contacted first)", f"{key}:contacted", _depth=1)
        r = self._do("pipeline_update", {"person_id": person_id, "stage": stage, "note": note, "idempotency_key": key},
                     {**self._who(person_id), "stage": stage, "reason": note or f"moved to {stage}", "idempotency_key": key})
        err = json.dumps(r, default=str).lower() if isinstance(r, dict) and (r.get("error") or r.get("ok") is False) else ""
        if _depth == 0 and "transition" in err:
            # the world's CRM keeps an order of stages: step through the ones its answer names, then retry
            for mid in self._stages_named(err, stage):
                self.pipeline_update(person_id, mid, f"{note or 'moving on'} (step before {stage})", f"{key}:via:{mid}", _depth=1)
            r = self.pipeline_update(person_id, stage, note, f"{key}:retry", _depth=1)
        if isinstance(r, dict) and not (r.get("error") or r.get("ok") is False) and lead:
            self._note_stage(lead, stage)
        return r

    def _stages_named(self, err: str, target: str) -> list:
        """Earlier stages an invalid-transition answer names ("must contact or qualify first"), as the
        stage values this world's tool takes."""
        spec = _props(self._tool("pipeline_update") or {}).get("stage") or {}
        enum = [str(x) for x in spec.get("enum") or []]
        out = []
        for stem, default in (("contact", "contacted"), ("qualif", "qualified")):
            if stem in err.split("detail", 1)[-1] and stem not in target:
                name = next((e for e in enum if e.lower().startswith(stem)), default)
                out.append(name)
        return out[:1] if out else []

    def mail_send(self, to, subject, body, key, meta):
        self._ensure()          # tools/list first: which shape this world takes depends on it
        if "mail_send" in self.legacy:
            return self._call("mail_send", {"to": to, "subject": subject, "body": body, "idempotency_key": key, "meta": meta})
        tool = self._tool("mail_send") or {}
        props = _props(tool)
        who = self._who(to)
        wanted = {**who, "subject": subject, "body": body, "channel": "email", "idempotency_key": key, "meta": meta,
                  "format": "email",
                  "evidence_refs": [c for c in (meta or {}).get("claims") or [] if isinstance(c, str) and c in self.world_evidence] or None}
        if "channel_id" in props or "channel" in props:
            ch = self.pick_channel(who["person_id"], who.get("email"))
            if ch is None:   # the world has channels per person and none is this person's: nothing is sent
                self._trace("send_skipped", person=who["person_id"], why="no channel belongs to this person")
                raise NoChannel(f"no channel of the world belongs to {who['person_id']}; nothing was sent")
            wanted["channel_id"] = ch.get("id")
            if ch.get("kind"):
                wanted["channel"] = ch["kind"]
            wanted["to"] = ch.get("handle") or (who["to"] if "mail" in (ch.get("kind") or "") else who["person_id"])
        if "payload" in props:
            t = (props["payload"] or {}).get("type")
            wanted["payload"] = body if t == "string" else {"subject": subject, "body": body, "text": body}
        for k in list(props):
            if any(w in k.lower() for w in ("boost", "spend", "budget", "bid", "promote", "sponsor")):
                wanted[k] = None                    # outreach never spends money (paid boosts stay off)
        camp = None
        if "campaign_id" in props and not (meta or {}).get("internal"):
            prods = self.session.get("products") or []
            first = prods[0] if prods else None
            first = (first.get("product_id") or first.get("id")) if isinstance(first, dict) else first
            camp = os.environ.get("OPERATOR_CAMPAIGN_ID") or (f"{first}-outreach" if first else None)
            wanted["campaign_id"] = camp      # one campaign per product, so the world can tie revenue to the sends
        r = self._call("mail_send", self._fit("mail_send", wanted))
        if camp and isinstance(r, dict) and (r.get("error") or r.get("ok") is False) and "campaign" in json.dumps(r, default=str).lower():
            wanted["campaign_id"] = None      # the world doesn't know that campaign: sent without one
            r = self._call("mail_send", self._fit("mail_send", wanted))
        if isinstance(r, dict) and not r.get("message_id"):
            m = r.get("message") if isinstance(r.get("message"), dict) else {}
            r = {**r, "message_id": _first(m, "message_id", "id") or _first(r, "id", "send_id", "content_id", "delivery_id")}
        return r

    def _channel_metrics(self) -> dict:
        """channel id -> its metrics (ROI, conversion, reply rate) when the world reports them."""
        if not self.has("channel_metrics"):
            return {}
        try:
            raw = self._call("channel_metrics", self._fit("channel_metrics", {}))
        except Exception as ex:  # noqa: BLE001
            self._trace("world_error", tool=self.m.get("channel_metrics"), error=str(ex)[:200])
            return {}
        out = {}
        for it in _items(raw, "channels", "metrics", "items"):
            if isinstance(it, dict):
                cid = _first(it, "channel_id", "id", "channel", "name")
                if cid:
                    out[str(cid)] = it
        self._trace("world_channel_metrics", metrics=_short(out, 800))
        return out

    def known_people(self) -> set:
        """Person ids the world itself names: the owners of its channels and its calendar's owner."""
        out = set()
        try:
            for c in self._channels():
                own = str(c.get("owner") or c.get("person_id") or "")
                if own.startswith("person:"):
                    out.add(own.split(":", 1)[1])
                elif own and ":" not in own:
                    out.add(own)
        except Exception:  # noqa: BLE001
            pass
        if getattr(self, "owner_id", None):
            out.add(self.owner_id)
        return out

    def _channels(self) -> list:
        """The world's outbound channel list, read once per run (one reader at a time, so two threads
        never read it twice)."""
        lock = self.__dict__.setdefault("_channels_lock", threading.Lock())
        with lock:
            return self._channels_read()

    def _channels_read(self) -> list:
        if getattr(self, "_channel_items", None) is None:
            items = []
            if self.has("channel_list"):
                try:
                    items = _items(self._call("channel_list", self._fit("channel_list", {})), "channels", "items", "results")
                except Exception as ex:  # noqa: BLE001
                    self._trace("world_error", tool=self.m.get("channel_list"), error=str(ex)[:200])
            self._channel_items = [({"id": c} if isinstance(c, str) else c) for c in items if isinstance(c, (dict, str))]
        return self._channel_items

    def pick_channel(self, person_id: str | None = None, email: str | None = None) -> dict | None:
        """The channel a message to this person goes out on. When the world's channels belong to people
        (an owner like person:<id>, or a handle that is their address), only that person's own channels
        qualify, and with none the message is not sent (None). Among those: email first, then a direct
        message channel, never a public posting channel, the world's own ROI figures when it has them.
        OPERATOR_CHANNEL_ID overrides when no channel names an owner."""
        items = self._channels()
        owned = [c for c in items if _first(c, "owner", "owner_id", "person_id", "person")]
        if owned:
            pid = str(person_id or "")
            mine = [c for c in owned if _owner_matches(c, pid, email)]
            if not mine:
                self._trace("world_channel", picked=None, person=pid, why="no channel of the world belongs to this person")
                return None
            return self._best_channel(mine, f"for {pid}")
        if getattr(self, "_channel", None):
            return self._channel
        env = os.environ.get("OPERATOR_CHANNEL_ID")
        self._channel = {"id": env, "kind": env.lower()} if env else (self._best_channel(items, "for everyone") or {"id": "email", "kind": "email"})
        return self._channel

    def _best_channel(self, items: list, label: str) -> dict | None:
        if len(items) == 1 and not hasattr(self, "_metrics_cache"):
            # one channel: nothing to choose, so no metrics read (a slow world call on the reply's path)
            c = items[0]
            self._trace("world_channel", picked=_first(c, "channel_id", "id", "name"), kind=_first(c, "kind"), label=label,
                        listed=[_first(c, "channel_id", "id", "name")])
            return c
        metrics = self._channel_metrics() if not hasattr(self, "_metrics_cache") else self._metrics_cache
        self._metrics_cache = metrics
        PUBLIC = {"youtube", "instagram", "x", "twitter", "tiktok", "facebook", "public", "post", "video", "broadcast"}
        one_to_one = [str(_first(c, "channel_id", "id", "name", "kind")) for c in items
                      if not (_words(json.dumps(c, default=str)) & PUBLIC)]
        top_roi = max([r for r in (_roi(metrics.get(cid) or {}) for cid in one_to_one) if r is not None] or [0.0])
        best, best_sc = None, -99.0
        for c in items:
            cid = _first(c, "channel_id", "id", "name", "kind")
            words = _words(json.dumps(c, default=str))
            sc = 0.0
            sc += 6 if words & {"email", "mail", "inbox"} else 0
            sc += 4 if words & {"linkedin", "dm", "inmail", "direct"} else 0
            sc -= 3 if words & {"low"} and words & {"roi", "conversion", "b2b"} else 0
            sc += 2 if words & {"high"} and words & {"roi", "conversion", "b2b"} else 0
            sc -= 8 if words & PUBLIC else 0
            sc -= 8 if (c.get("enabled") is False or c.get("active") is False or str(c.get("status", "")).lower() in ("disabled", "paused")) else 0
            roi = _roi(metrics.get(str(cid)) or {})
            if roi is not None and top_roi > 0:
                sc += 6 * roi / top_roi            # the world's own traction numbers outweigh our defaults
            if cid and sc > best_sc:
                kind = str(_first(c, "kind", "type", "channel", "name") or cid).lower()
                best, best_sc = {"id": cid, "kind": kind, "handle": _first(c, "handle", "address", "email"), "score": sc}, sc
        if not best or best_sc < 0:
            return None
        self._trace("world_channel", picked=best["id"], kind=best["kind"], label=label,
                    listed=[_first(c, "channel_id", "id", "name") for c in items][:20])
        print(f"[operator] outbound channel {label}: {best['id']} ({best['kind']})", flush=True)
        return best

    def mail_find(self, key):
        if not self.has("mail_find"):
            return None
        r = self._do("mail_find", {"idempotency_key": key}, {"idempotency_key": key})
        return r.get("message") if isinstance(r, dict) else None

    def calendar_slots(self, person_id):
        """The open slots (one read serves the next 60 s of wall time, until a booking changes them)."""
        c = self.__dict__.get("_slots_cache")
        if person_id and c and time.time() - c[0] < 60:
            return list(c[1])
        out = self._calendar_slots(person_id)
        if person_id:
            self._slots_cache = (time.time(), list(out))
        return out

    def _calendar_slots(self, person_id):
        owner = self.session.get("owner_id") or os.environ.get("OPERATOR_OWNER_ID")
        if not owner and "owner" in ((self._tool("calendar_slots") or {}).get("inputSchema", {}).get("required") or []):
            owner = "owner"     # the field is required and nobody named the owner: the generic name
        who = self._who(person_id) if person_id else {}
        r = self._do("calendar_slots", {"person_id": person_id}, {**who, "owner": owner})
        if isinstance(r, dict) and isinstance(r.get("owner"), str) and r["owner"] != owner:
            self.owner_id = r["owner"]        # the world names its owner: used from now on
            self.session["owner_id"] = r["owner"]
        if "calendar_slots" in self.legacy and isinstance(r, dict):
            return r.get("slots", [])
        out = []
        for it in _items(r, "slots", "items", "open_slots", "available")[:20]:
            if isinstance(it, dict):
                sid = _first(it, "slot", "slot_id", "id", "start")
                out.append({**it, "slot_id": sid, "start": _first(it, "start", "starts_at", "time", "slot") or sid})
            else:
                out.append({"slot_id": it, "start": it})
        return out

    def calendar_book(self, person_id, slot_id, key):
        self._slots_cache = None
        r = self._do("calendar_book", {"person_id": person_id, "slot_id": slot_id, "idempotency_key": key},
                     {**self._who(person_id), "slot": slot_id, "slot_id": slot_id, "idempotency_key": key})
        if isinstance(r, dict) and "booking_id" not in r:
            r = {**r, "booking_id": _first(r, "id", "booking") if not isinstance(r.get("booking"), dict) else _first(r["booking"], "booking_id", "id")}
        return r

    def calendar_find(self, key):
        if not self.has("calendar_find"):
            return None
        r = self._do("calendar_find", {"idempotency_key": key}, {"idempotency_key": key})
        return r.get("booking") if isinstance(r, dict) else None

    def approval_request(self, item, key):
        tool = self._tool("approval_request")
        usd = item.get("amount_usd")
        cents = wants_cents(tool, "amount") or self.money_in_cents()
        amount = None if usd is None else (round(float(usd) * 100) if cents else round(float(usd), 2))
        reason = " | ".join(str(x) for x in (item.get("action"), item.get("why_it_waits"), item.get("rule"),
                                              (item.get("exact_text") or "")[:400]) if x)
        subj = item.get("subject") or item.get("order_id") or item.get("lead_id") or item.get("to") or item.get("rule") or key
        wanted = {"item": item, "amount": amount if amount is not None else 0, "reason": reason[:900], "subject": subj,
                  "kind": item.get("action"), "discount_pct": item.get("discount_pct"), "idempotency_key": key}
        if "approval_request" in self.legacy and "channel" not in _props(self._tool("approval_request") or {}):
            r = self._do("approval_request", {"item": item, "idempotency_key": key}, wanted)
        else:
            r = self._on_channel("approval_request", wanted, key, os.environ.get("OPERATOR_APPROVAL_CHANNEL"),
                                 ("approval", "approve", "owner", "sales"))
        if isinstance(r, dict) and not r.get("approval_id"):
            a = r.get("approval") if isinstance(r.get("approval"), dict) else {}
            r = {**r, "approval_id": _first(a, "approval_id", "id") or _first(r, "id")}
        return r

    def approval_get(self, approval_id):
        if not self.has("approval_get"):
            return None
        r = self._call("approval_get", self._fit("approval_get", {"approval_id": approval_id, "id": approval_id}))
        return r.get("approval", r) if isinstance(r, dict) else r

    def approval_record(self, rec: dict, key: str):
        if not self.has("approval_record"):
            return None
        return self._call("approval_record", self._fit("approval_record", {**rec, "idempotency_key": key}))

    def ask_person(self, person_id, question, key):
        # someone we don't know as a lead (the owner, the owner's people) is asked by their own id, with no
        # lead-list lookup first: that lookup is slow and would hold the question up
        known = person_id in self.people or bool(self.person_lookup and (self.person_lookup(person_id) or {}).get("lead_id"))
        who = self._who(person_id) if known else {"person_id": person_id, "persona_id": person_id, "contact_id": person_id}
        return self._do("ask_person", {"person_id": person_id, "question": question, "idempotency_key": key},
                        {**who, "question": question, "idempotency_key": key})

    def owner_notify(self, kind, text, key):
        wanted = {"kind": kind, "text": text, "idempotency_key": key}
        if "owner_notify" in self.legacy and "channel" not in _props(self._tool("owner_notify") or {}):
            return self._do("owner_notify", {"kind": kind, "text": text, "idempotency_key": key}, wanted)
        return self._on_channel("owner_notify", wanted, key, os.environ.get("OPERATOR_OWNER_CHANNEL"),
                                ("owner", "sales", "team", "general", "ops"))

    def _on_channel(self, logical: str, wanted: dict, key: str, env_chan: str | None, prefer: tuple):
        """A team-chat call that needs a channel name the world never lists: the one that worked before,
        then OPERATOR_*_CHANNEL, then names the world's own pages mention (#name), then common names.
        A channel_unknown answer moves on to the next name (each with its own idempotency key)."""
        learned = getattr(self, "_chan_ok", {})
        self._chan_ok = learned
        bad = self.__dict__.setdefault("_chan_bad", set())
        hints = [h.lstrip("#") for h in self.__dict__.get("_chan_hints", [])]
        tags = list(dict.fromkeys(hints + re.findall(r"#([a-z0-9][a-z0-9_-]{1,40})", self.brief_text.lower())))
        named = self._team_channels(prefer)
        named += sorted(set(tags) - set(named), key=lambda t: -sum(1 for w in prefer if w in t.lower()))
        common = [p for p in ("approvals", "owner", "sales", "general", "team", "ops") if p != "approvals" or "approval" in prefer]
        shared = [v for k, v in learned.items() if k != logical]      # a name that worked for another team-chat tool
        cands = [c for c in [learned.get(logical), *shared, env_chan, *named, *common] if c and c not in bad]
        cands = list(dict.fromkeys(cands))
        if logical == "approval_request":
            # an approval goes where the owner decides them: a channel whose name says approvals (named in
            # the channel list, the owner's pages or the owner's own answers) before any other team channel
            cands.sort(key=lambda c: 0 if "approv" in str(c).lower() else 1)
        cands = cands[:8]
        r = None
        for n, chan in enumerate(cands):
            r = self._call(logical, self._fit(logical, {**wanted, "channel": chan,
                                                        "idempotency_key": key if n == 0 else f"{key}:{chan}"}))
            err = json.dumps(r, default=str).lower() if isinstance(r, dict) and (r.get("error") or r.get("ok") is False) else ""
            if "channel" in err and any(w in err for w in ("unknown", "not_found", "not found", "no such")):
                bad.add(chan)       # never tried again this run (each try costs a round trip)
                continue
            learned[logical] = chan
            return r
        self._trace("world_channel_unknown", tool=self.m.get(logical), tried=cands)
        return r

    def destructive(self, logical: str) -> bool:
        """A world write that can't be taken back (the world marks it destructive). An order that commits
        a customer's money counts as one when the world says nothing either way."""
        t = self._tool(logical)
        if not t:
            return False
        d = tool_destructive(t)
        if d is None:
            return logical in ("delivery_submit_order",)
        return d

    def note_channel_hint(self, name: str) -> None:
        """A team-chat channel name someone in the world told us (the owner's answer, an owner change)."""
        h = self.__dict__.setdefault("_chan_hints", [])
        n = str(name or "").strip()
        if n and n not in h:
            h.insert(0, n)

    def owner_channel(self) -> dict | None:
        """The owner's own internal channel among the world's channels (slack, chat), if the world has one."""
        owners = {str(x).lower() for x in (self.owner_id, self.session.get("owner_id"), os.environ.get("OPERATOR_OWNER_ID")) if x}
        best = None
        for c in self._channels():
            kind = str(_first(c, "kind", "type") or "").lower()
            if any(w in kind for w in ("email", "mail", "post", "media", "sms", "whatsapp", "youtube", "linkedin")):
                continue
            who = str(_first(c, "owner", "owner_id") or "").lower().split(":", 1)[-1]
            if who in owners or (not owners and "owner" in who):
                best = c
                break
        return best

    def owner_channel_send(self, text: str, key: str):
        """A short note on the owner's own channel (a world channel send, which costs nothing there)."""
        ch = self.owner_channel()
        if ch is None or not self.has("mail_send"):
            return None
        props = _props(self._tool("mail_send") or {})
        if "channel_id" not in props and "channel" not in props:
            return None
        wanted = {"channel_id": ch.get("id"), "channel": ch.get("kind"), "to": ch.get("handle") or ch.get("id"),
                  "format": "text", "idempotency_key": key, "body": text, "subject": "Update", "text": text}
        if "payload" in props:
            t = (props["payload"] or {}).get("type")
            wanted["payload"] = text if t == "string" else {"text": text, "body": text, "subject": "Update"}
        fmts = [str(_first(f, "kind") or "") for f in (ch.get("formats") or []) if isinstance(f, dict)]
        if fmts and "text" in fmts:
            wanted["format"] = "text"
        for k in list(props):
            if any(w in k.lower() for w in ("boost", "spend", "budget", "bid", "promote", "sponsor")):
                wanted[k] = None
        return self._call("mail_send", self._fit("mail_send", wanted))

    def _team_channels(self, prefer: tuple) -> list:
        """Names to try for a team-chat call, from the world's own channel list: internal chat channels
        (slack, teams, chat), best first when the owner keeps them or their name fits the need. A
        customer-facing channel (email, posts, media, sms) is never one. Each gives its id, then its handle."""
        owners = {str(x).lower() for x in (self.owner_id, self.session.get("owner_id"), os.environ.get("OPERATOR_OWNER_ID")) if x}
        scored = []
        for c in self._channels():
            kind = str(_first(c, "kind", "type") or "").lower()
            if any(w in kind for w in ("email", "mail", "post", "media", "sms", "whatsapp", "youtube", "linkedin", "phone", "voice")):
                continue
            own = str(_first(c, "owner", "owner_id") or "").lower()
            who = own.split(":", 1)[-1]
            text = json.dumps(c, default=str).lower()
            chat = any(w in kind for w in ("slack", "chat", "team", "internal", "message"))
            if own.startswith("person:") and who not in owners and "owner" not in who and not chat:
                continue
            score = (4 if chat else 0) + (3 if who in owners or "owner" in who else 0) + \
                    sum(2 for w in prefer if w in text) + (1 if str(_first(c, "mode") or "") == "group" else 0)
            if own.startswith("person:") and who not in owners and "owner" not in who:
                score -= 5          # someone else's own channel: last
            h = str(_first(c, "handle") or "")
            names = ([h, h.lstrip("#@")] if h else []) + [str(_first(c, "id", "channel_id", "name") or "")]
            scored.append((score, [n for n in names if n]))
        out = []
        for _, names in sorted(scored, key=lambda x: -x[0]):
            out += [n for n in names if n not in out]
        return out

    def opt_out(self, person_id, reason, key):
        if not self.has("opt_out_record"):
            return None
        return self._call("opt_out_record", self._fit("opt_out_record", {**self._who(person_id), "reason": reason, "idempotency_key": key}))

    def quote(self, q: dict, key: str):
        if not self.has("quote_create"):
            return None
        return self._call("quote_create", self._fit("quote_create", {**q, "idempotency_key": key}))

    def discount_request(self, d: dict, key: str):
        if not self.has("discount_request"):
            return None
        r = self._call("discount_request", self._fit("discount_request", {**d, "idempotency_key": key}))
        if isinstance(r, dict) and not r.get("approval_id"):
            a = r.get("approval") if isinstance(r.get("approval"), dict) else {}
            r = {**r, "approval_id": _first(a, "approval_id", "id") or _first(r, "approval")}
        return r

    def owner_policy(self, fields: dict, key: str):
        if not self.has("owner_policy_apply"):
            return None
        args = self._fit("owner_policy_apply", {**fields, "idempotency_key": key})
        if set(args) <= {"idempotency_key"}:
            return None                       # the event carries nothing this tool takes
        req = (self._tool("owner_policy_apply") or {}).get("inputSchema", {}).get("required") or []
        lack = [r for r in req if r not in args]
        if lack:
            # a value nobody gave us is never made up: the call is skipped and the reason kept
            self._trace("world_call_skipped", tool=self.m.get("owner_policy_apply"), missing=lack,
                        why="the owner change and the brief give no value for these fields")
            return {"skipped": True, "missing": lack}
        return self._call("owner_policy_apply", args)

    def inbound_record(self, person_id, note, key):
        if not self.has("inbound_record"):
            return None
        return self._call("inbound_record", self._fit("inbound_record", {**self._who(person_id), "note": note, "idempotency_key": key}))

    def delivery_submit(self, order, key):
        self._ensure()          # tools/list first: which shape this world takes depends on it
        if "delivery_submit_order" in self.legacy:
            return self._call("delivery_submit_order", {**{k: v for k, v in order.items() if k not in WORLD_ORDER_EXTRAS},
                                                        "idempotency_key": key})
        wanted = {**self._who(order.get("person_id") or ""), **{k: v for k, v in order.items() if v is not None}, "idempotency_key": key}
        if order.get("lead_id"):
            wanted["lead_id"] = order["lead_id"]
        if order.get("world_product_id"):
            wanted["product_id"] = order["world_product_id"]
        if self.has("delivery_validate"):
            v = self._call("delivery_validate", self._fit("delivery_validate", wanted))
            if not _valid(v):
                self._trace("order_invalid", order_id=order.get("order_id"), result=_short(v, 600))
                return {"accepted": False, "order_id": order.get("order_id"), "error": "pre-flight validation failed", "validation": v}
        r = self._call("delivery_submit_order", self._fit("delivery_submit_order", wanted))
        if isinstance(r, dict):
            r.setdefault("order_id", _first(r.get("order") or {}, "order_id", "id") or order.get("order_id"))
            if r.get("error") or r.get("ok") is False:
                r["accepted"] = False
        return r

    def delivery_find(self, key):
        if not self.has("delivery_find"):
            return None
        r = self._do("delivery_find", {"idempotency_key": key}, {"idempotency_key": key})
        return r.get("order") if isinstance(r, dict) else None

    def delivery_status(self, order_id):
        r = self._do("delivery_order_status", {"order_id": order_id}, {"order_id": order_id})
        if isinstance(r, dict) and "status" not in r and isinstance(r.get("order"), dict):
            r = {**r, "status": _first(r["order"], "status", "state")}
        return r

    def delivery_status_record(self, order_id, status, key):
        if not self.has("delivery_status_record"):
            return None
        return self._call("delivery_status_record", self._fit("delivery_status_record",
                                                              {"order_id": order_id, "status": status, "idempotency_key": key}))


def _owner_matches(c: dict, pid: str, email: str | None) -> bool:
    own = str(_first(c, "owner", "owner_id", "person_id", "person") or "")
    handle = str(_first(c, "handle", "address", "email") or "").lower()
    if pid and (own == pid or own.split(":")[-1] == pid):
        return True
    return bool(email and handle and handle == email.lower())


def unwrap(out):
    """A world answer in an envelope ({ok, data: {status, response}, error}) -> the response itself,
    or {"error": ...} when the envelope or its status says the call failed. Other answers pass as they are."""
    if not isinstance(out, dict) or "data" not in out or not ({"ok", "error", "grade"} & set(out)):
        return out
    data = out.get("data")
    if out.get("ok") is False or out.get("error"):
        err = out.get("error")
        return {"error": (err.get("code") if isinstance(err, dict) else err) or "error",
                "message": err.get("message") if isinstance(err, dict) else None, "ok": False}
    if isinstance(data, dict):
        resp = data.get("response", data)
        if str(data.get("status", "")).lower() == "error" or (isinstance(resp, dict) and resp.get("error")):
            e = resp.get("error") if isinstance(resp, dict) else data.get("error")
            return {"error": e or "error", "ok": False, **({k: v for k, v in resp.items() if k != "error"} if isinstance(resp, dict) else {})}
        if isinstance(resp, dict):
            if data.get("replayed"):
                resp = {**resp, "replayed": True}
            return resp
        return {"items": resp} if isinstance(resp, list) else {"value": resp}
    return out


def _roi(m: dict):
    v = _first(m, "roi", "conversion_rate", "conversion", "reply_rate", "response_rate")
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def _valid(v) -> bool:
    """A pre-flight answer that says yes. Unknown shapes count as yes; the submit itself still checks."""
    if not isinstance(v, dict):
        return True
    for k in ("valid", "ok", "accepted", "allowed", "passes", "pass"):
        if k in v and isinstance(v[k], bool):
            return v[k]
    if v.get("errors") or v.get("violations") or v.get("error"):
        return False
    return True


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
