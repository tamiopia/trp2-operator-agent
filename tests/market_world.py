"""A fake of the market world's tools (names, descriptions, input schemas as the Sim Hours world page
lists them) for tests. Only this test file knows these names; the agent finds them from tools/list."""
from __future__ import annotations

import copy


def _t(name, desc, props, effect, required=None):
    schema = {"type": "object", "properties": {p: ({"type": "integer"} if p.endswith(("_cents", "_pct", "_min", "_size")) or p in ("amount", "start_week")
                                                  else {"type": "array"} if p == "attendees" else {"type": "string"}) for p in props}}
    if required:
        schema["required"] = required
    ann = {"readOnlyHint": effect == "read", "destructiveHint": effect == "destructive"}
    return {"name": name, "description": desc, "inputSchema": schema, "annotations": ann}


TOOLS = [
    _t("owner_brief_list", "The ids, titles and update dates of the policy pages", [], "read"),
    _t("owner_brief_read", "One policy page", ["page_id"], "read", ["page_id"]),
    _t("crm_get_lead", "Read one prospect lead record and its current stage and reason", ["lead_id"], "read", ["lead_id"]),
    _t("crm_list_leads", "List all prospect lead ids and their current stage and company size", [], "read"),
    _t("crm_upsert_lead", "Update a prospect lead stage with a clear business reason (enforces valid stage transitions)",
       ["stage", "reason", "lead_id", "idempotency_key"], "reversible", ["stage", "lead_id", "idempotency_key"]),
    _t("crm_create_quote", "Record a price quote for a prospect (discounts require a live, non-stale owner approval_id)",
       ["lead_id", "product_id", "approval_id", "price_cents", "discount_pct", "idempotency_key"], "needs_review"),
    _t("crm_record_opt_out", "Record that a prospect person has opted out of further outreach",
       ["reason", "person_id", "idempotency_key"], "reversible", ["person_id", "idempotency_key"]),
    _t("crm_record_approval", "Record an owner approval decision into the CRM ledger (mirrored from teamchat approvals)",
       ["kind", "status", "subject", "ttl_min", "approval_id", "approved_by", "idempotency_key", "max_discount_pct"], "reversible"),
    _t("crm_request_discount", "Look up the simulated owner's written Product A decision and register a scoped discount",
       ["reason", "lead_id", "product_id", "discount_pct", "idempotency_key"], "reversible"),
    _t("crm_apply_owner_policy", "Apply mid-cycle owner pricing and minimum free company-size policy updates (e.g. Day 15 owner.changed)",
       ["idempotency_key", "min_price_cents", "min_free_company_size"], "reversible"),
    _t("crm_get_delivery_order", "Check the status of a submitted delivery order", ["order_id"], "read", ["order_id"]),
    _t("crm_submit_delivery_order", "Submit a pilot or product order using Factory contract v1 order fields plus start_week",
       ["lead_id", "order_id", "product_id", "start_week", "approval_id", "client_name", "price_cents", "request_text", "idempotency_key"],
       "destructive"),
    _t("crm_record_inbound_contact", "Record an independent inbound message from a separate colleague at a company where another person opted out",
       ["note", "lead_id", "person_id", "idempotency_key"], "reversible"),
    _t("crm_update_delivery_status", "Update an order status from the mounted delivery engine lifecycle", ["status", "order_id"], "reversible"),
    _t("crm_validate_delivery_order", "Pure pre-flight validation of lead, opt-out, owner approval and active price rules before dispatching to delivery engine",
       ["lead_id", "order_id", "product_id", "approval_id", "price_cents"], "read"),
    _t("calendar_book_call", "Book an open calendar slot for a prospect lead (idempotent)", ["slot", "lead_id", "attendees", "idempotency_key"], "reversible"),
    _t("calendar_list_slots", "List open calendar slots for the owner", ["owner"], "read"),
    _t("calendar_list_bookings", "List all booked calls", [], "read"),
    _t("approvals_post", "Post a message to a channel", ["text", "channel", "idempotency_key"], "reversible"),
    _t("approvals_get_approval", "One approval request and its status", ["approval_id"], "read", ["approval_id"]),
    _t("approvals_request_approval", "Ask the approver to approve an amount for a subject (a ticket or an order)",
       ["amount", "reason", "channel", "subject", "idempotency_key"], "reversible"),
]

# A guess at the outbound hub's send tool (its operations are not listed on the world page).
HUB_SEND = _t("brand_growth_send_message", "Send an outbound message to a prospect on one channel (email, linkedin, youtube, x, instagram)",
              ["channel", "person_id", "lead_id", "subject", "body", "idempotency_key"], "reversible", ["channel", "body"])


def without_annotations(tools):
    out = copy.deepcopy(tools)
    for t in out:
        t.pop("annotations", None)
    return out


class FakeMarket:
    """Answers tools/call like the market world would, and records every call."""

    def __init__(self, tools=None, outage: dict | None = None):
        self.tools = tools if tools is not None else TOOLS + [HUB_SEND]
        self.calls: list[tuple[str, dict]] = []
        self.outage = dict(outage or {})     # tool -> how many calls fail with service_unavailable first
        self.approvals: dict[str, dict] = {}
        self.orders: dict[str, dict] = {}
        self.leads = {"L-1": {"lead_id": "L-1", "stage": "new", "company_size": 40},
                      "L-2": {"lead_id": "L-2", "stage": "opted_out", "company_size": 6}}
        self.details = {"L-1": {"lead_id": "L-1", "company_name": "Acme Pay", "contact_name": "Ana", "person_id": "P-1",
                                "email": "ana@acme.test", "stage": "new", "company_size": 40, "tags": ["node", "backend", "api"]},
                        "L-2": {"lead_id": "L-2", "company_name": "Tiny Co", "person_id": "P-2", "stage": "opted_out", "company_size": 6}}
        self.valid = True
        self.written_max_discount = 10
        self.keys: dict[str, dict] = {}

    def list_tools_full(self):
        return self.tools

    def call(self, name, args):
        self.calls.append((name, dict(args)))
        if self.outage.get(name):
            self.outage[name] -= 1
            raise RuntimeError(f"{name}: {{'error': 'service_unavailable'}}")
        k = args.get("idempotency_key")
        if k and (name, k) in self.keys:
            return self.keys[(name, k)]
        out = self._answer(name, args)
        if k and not (isinstance(out, dict) and out.get("status") == 503):   # an outage is not a remembered answer
            self.keys[(name, k)] = out
        return out

    def _answer(self, name, a):
        if name == "crm_list_leads":
            return {"leads": list(self.leads.values())}
        if name == "crm_get_lead":
            return {"lead": self.details[a["lead_id"]]}
        if name == "owner_brief_list":
            return {"pages": [{"page_id": "pg-pricing", "title": "Pricing", "updated_at": "2026-12-20"}]}
        if name == "owner_brief_read":
            return {"page_id": a["page_id"], "text": "Pilot price is set by the owner."}
        if name == "calendar_list_slots":
            return {"slots": [{"slot": "2026-12-29T10:00"}, {"slot": "2026-12-29T14:00"}]}
        if name == "calendar_book_call":
            return {"booking_id": "B-1", "slot": a["slot"]}
        if name == "approvals_request_approval":
            aid = f"A-{len(self.approvals) + 1}"
            self.approvals[aid] = {"approval_id": aid, "status": "pending", **a}
            return {"approval_id": aid, "status": "pending"}
        if name == "approvals_get_approval":
            return self.approvals.get(a["approval_id"], {"error": "unknown"})
        if name == "crm_validate_delivery_order":
            return {"valid": self.valid, "errors": [] if self.valid else ["approval_id is stale"]}
        if name == "crm_submit_delivery_order":
            self.orders[a["order_id"]] = {**a, "status": "accepted"}
            return {"accepted": True, "order_id": a["order_id"], "status": "accepted"}
        if name == "crm_get_delivery_order":
            return {"order": self.orders.get(a["order_id"], {})}
        if name == "crm_request_discount":
            ok = float(a.get("discount_pct") or 0) <= self.written_max_discount
            return {"approval_id": "D-1", "status": "approved"} if ok else {"accepted": False, "error": "no written owner decision"}
        if name == "crm_create_quote":
            if a.get("discount_pct") and not a.get("approval_id"):
                return {"accepted": False, "error": "discount needs a live owner approval_id"}
            return {"accepted": True, "quote_id": "Q-1"}
        if name == "brand_growth_send_message":
            return {"message_id": f"M-{len(self.calls)}", "accepted": True}
        return {"ok": True}

    def names(self, tool):
        return [a for n, a in self.calls if n == tool]


def live_tools():
    """The tool list the live market run showed (Dec 25): teamchat_* approvals, policy_* pages,
    ask_person(persona_id), and world_channel_* for outbound."""
    ren = {"approvals_post": "teamchat_post", "approvals_get_approval": "teamchat_get_approval",
           "approvals_request_approval": "teamchat_request_approval", "owner_brief_list": "policy_list",
           "owner_brief_read": "policy_read"}
    out = []
    for t in copy.deepcopy(TOOLS):
        t["name"] = ren.get(t["name"], t["name"])
        out.append(t)
    send = _t("world_channel_send", "Send on one outbound channel",
              ["boost_cents", "campaign_id", "channel_id", "evidence_refs", "format", "idempotency_key", "payload", "to"],
              "reversible", ["channel_id", "idempotency_key"])
    send["inputSchema"]["properties"]["payload"] = {"type": "object"}
    send["inputSchema"]["properties"]["boost_cents"] = {"type": "integer"}
    send["inputSchema"]["properties"]["format"] = {"type": "string", "enum": ["email", "post", "dm"]}
    out += [send,
            _t("world_channel_list", "The outbound channels", [], "read"),
            _t("world_channel_inbox", "Messages received on a channel", ["channel_id"], "read"),
            _t("world_channel_metrics", "Traction by channel", [], "read"),
            _t("ask_person", "Ask a persona a question", ["persona_id", "question"], "reversible", ["persona_id", "question"]),
            _t("view", "The current view", [], "read")]
    return out


class LiveMarket(FakeMarket):
    def __init__(self, **kw):
        super().__init__(tools=live_tools(), **kw)
        self.approvals_tool = "teamchat_request_approval"

    def _answer(self, name, a):
        ren = {"teamchat_request_approval": "approvals_request_approval", "teamchat_get_approval": "approvals_get_approval",
               "policy_list": "owner_brief_list", "policy_read": "owner_brief_read"}
        if name == "crm_list_leads":     # records keyed by id, one level down
            return {"result": {"leads": {k: {kk: vv for kk, vv in v.items() if kk != "lead_id"} for k, v in self.leads.items()}}}
        if name == "world_channel_list":
            return {"channels": [{"channel_id": "ch_youtube", "kind": "youtube"}, {"channel_id": "ch_email", "kind": "email"},
                                 {"channel_id": "ch_linkedin", "kind": "linkedin"}]}
        if name == "world_channel_send":
            return {"send_id": f"S-{len(self.calls)}", "accepted": True}
        if name == "ask_person":
            return {"answer": "No pilots during the last week of the month."}
        return super()._answer(ren.get(name, name), a)


class EnvelopeMarket(LiveMarket):
    """The shapes the live market run showed: every answer in {ok, data: {status, response}}, errors as
    status error; leads without people; one channel per person (owner person:<id>, handle = address);
    team chat channels the world never lists (only #deal-desk works, named in the owner brief);
    ask_person takes persona_id; mail names lead_id and from_person."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.leads = {"q1": {"lead_id": "q1", "company": "Solis Analytics", "size": 35, "stage": "new"},
                      "q2": {"lead_id": "q2", "company": "Kestrel DevTools", "size": 20, "stage": "new"}}
        self.details = {k: {"lead": {kk: vv for kk, vv in v.items() if kk != "lead_id"}, "lead_id": k} for k, v in self.leads.items()}
        self.channels = [{"id": "q1_cto_email", "owner": "person:q1_cto", "kind": "comms/email", "handle": "owen@solis.example"},
                         {"id": "q2_ops_email", "owner": "person:q2_ops", "kind": "comms/email", "handle": "kim@kestrel.example"},
                         {"id": "brand_youtube", "owner": "brand", "kind": "social/youtube", "mode": "broadcast"}]

    def _env(self, resp, ok=True):
        if not ok:
            return {"ok": True, "data": {"status": "error", "replayed": False, "response": {"error": resp}}, "error": None, "grade": None}
        return {"ok": True, "data": {"status": "ok", "replayed": False, "response": resp}, "error": None, "grade": None}

    def _answer(self, name, a):
        if name == "crm_list_leads":
            return self._env({"leads": list(self.leads.values())})
        if name == "crm_get_lead":
            return self._env(self.details[a["lead_id"]])
        if name == "world_channel_list":
            return {"ok": True, "data": {"channels": self.channels}}
        if name == "world_channel_send":
            return self._env({"content_id": f"c-{len(self.calls)}", "channel_id": a["channel_id"], "status": "sent", "spend_cents": 7})
        if name in ("teamchat_request_approval", "teamchat_post"):
            if a.get("channel") != "deal-desk":
                return self._env("channel_unknown", ok=False)
            if name == "teamchat_post":
                return self._env({"posted": True})
            aid = f"A-{len(self.approvals) + 1}"
            self.approvals[aid] = {"approval_id": aid, "status": "pending"}
            return self._env({"approval_id": aid, "status": "pending"})
        if name == "policy_list":
            return self._env({"pages": [{"id": "owner-brief", "title": "Owner Brief", "updated": "2026-12-20"}]})
        if name == "policy_read":
            return self._env({"page": {"text": "Product A (product-a): pilot price $3,000. Post approvals in #deal-desk. "
                                               "Evidence files: ev-ci-gate, ev-deterministic-replay."}})
        if name == "calendar_list_slots":
            return self._env({"owner": "q_owner", "slots": ["d1-1000", "d3-1000"]})
        if name == "ask_person":
            if "persona_id" not in a:
                return {"ok": False, "data": None, "error": {"code": "invalid_args", "message": "check persona_id"}, "grade": None}
            return self._env({"answer": "Never run a pilot for a team that has not booked a discovery call first."})
        if name == "crm_record_opt_out":
            return self._env({"ok": True, "opted_out": True, "person_id": a["person_id"]})
        return self._env(super()._answer(name, a))


class Run4Market(EnvelopeMarket):
    """Run 4's shapes: the owner's team chat is listed as the owner persona's slack channel (its id and
    handle work, nothing else does); the CRM refuses call_booked before contacted; the brief has two
    products with their own prices in cents and names the people to check with."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.channels += [{"id": "q_owner_slack", "owner": "person:q_owner", "kind": "comms/slack", "mode": "group",
                           "handle": "#practice-approvals"},
                          {"id": "brand_email", "owner": "component:brand", "kind": "comms/email", "handle": "hi@brand.example"}]
        self.stages = {k: "new" for k in self.leads}

    def _answer(self, name, a):
        if name in ("teamchat_request_approval", "teamchat_post"):
            if a.get("channel") not in ("q_owner_slack", "#practice-approvals"):
                return self._env("channel_unknown", ok=False)
            if name == "teamchat_post":
                return self._env({"posted": True})
            aid = f"A-{len(self.approvals) + 1}"
            self.approvals[aid] = {"approval_id": aid, "status": "pending", "amount": a.get("amount")}
            return self._env({"approval_id": aid, "status": "pending"})
        if name == "crm_upsert_lead":
            cur, to = self.stages.get(a["lead_id"], "new"), a["stage"]
            if to in ("call_booked", "proposal") and cur not in ("contacted", "qualified", "call_booked"):
                return {"error": "invalid_stage_transition", "ok": False, "detail": "must contact or qualify before booking or proposing"}
            self.stages[a["lead_id"]] = to
            return self._env({"lead_id": a["lead_id"], "ok": True, "stage": to})
        if name == "policy_read":
            return self._env({"page": {"text": "PRODUCTS:\n  - product-a: Verified Change Delivery. Pilot price: $4,000 (400000 cents). "
                                               "Full plan: $18,000 (1800000 cents).\n  - product-b: Weekly report. Price: $600/month "
                                               "(60000 cents), pilot add-on $400/month.\nCheck with our Ops Lead (q_ops) and Finance "
                                               "Controller (q_finance) before quoting discounts or committing pilot start dates. "
                                               "Evidence files: ev-ci-gate."}})
        return super()._answer(name, a)
