"""The agent against a world whose tools it has never seen by name (the market world's CRM,
calendar, approvals and outbound hub): tools are found from tools/list by name, description,
read/write and input schema, and every call is shaped by the tool's own schema."""
import json
import os
import tempfile
from pathlib import Path

from helpers import ev
from market_world import HUB_SEND, TOOLS, FakeMarket, without_annotations

from operator_agent.world.mcp import McpWorld, map_world_tools

EXPECTED = {
    "brief": "owner_brief_list", "brief_page": "owner_brief_read", "pipeline_list": "crm_list_leads", "lead_get": "crm_get_lead",
    "pipeline_update": "crm_upsert_lead", "mail_send": "brand_growth_send_message", "calendar_slots": "calendar_list_slots",
    "calendar_book": "calendar_book_call", "bookings_list": "calendar_list_bookings", "approval_request": "approvals_request_approval",
    "approval_get": "approvals_get_approval", "approval_record": "crm_record_approval", "owner_notify": "approvals_post",
    "delivery_submit_order": "crm_submit_delivery_order", "delivery_validate": "crm_validate_delivery_order",
    "delivery_order_status": "crm_get_delivery_order", "delivery_status_record": "crm_update_delivery_status",
    "opt_out_record": "crm_record_opt_out", "quote_create": "crm_create_quote", "discount_request": "crm_request_discount",
    "owner_policy_apply": "crm_apply_owner_policy", "inbound_record": "crm_record_inbound_contact",
}


def test_every_need_maps_to_the_right_tool_with_or_without_annotations():
    for tools in (TOOLS + [HUB_SEND], without_annotations(TOOLS + [HUB_SEND])):
        m, missing, _ = map_world_tools(tools, {})
        assert m == EXPECTED
        assert set(missing) == {"mail_find", "calendar_find", "ask_person", "delivery_find", "channel_list", "channel_inbox", "channel_metrics"}


def test_no_send_tool_is_reported_missing_and_never_guessed():
    m, missing, _ = map_world_tools(TOOLS, {})
    assert "mail_send" in missing and "mail_send" not in m
    assert m["owner_notify"] == "approvals_post"     # a team channel post is never used to mail a prospect


def world(fake=None):
    fake = fake or FakeMarket()
    w = McpWorld("http://world.test/mcp", "tok", client=fake)
    w.retry_sleep = 0
    return w, fake


def test_leads_become_people_with_their_lead_id():
    w, f = world()
    market = w.pipeline_list()
    people = {p["id"]: p for p in market["people"]}
    assert people["P-1"]["lead_id"] == "L-1" and people["P-1"]["email"] == "ana@acme.test"
    assert people["P-2"]["do_not_contact"] is True               # the CRM shows the lead opted out
    assert {c["id"]: c["size"] for c in market["companies"]} == {"L-1": 40, "L-2": 6}


def test_calls_are_shaped_by_each_tools_schema():
    w, f = world()
    w.pipeline_list()
    w.pipeline_update("P-1", "contacted", "", "k1")
    assert f.names("crm_upsert_lead")[-1] == {"lead_id": "L-1", "stage": "contacted", "reason": "moved to contacted", "idempotency_key": "k1"}
    w.mail_send("P-1", "Hello", "body text", "k2", {"x": 1})
    a = f.names("brand_growth_send_message")[-1]
    assert a["person_id"] == "P-1" and a["lead_id"] == "L-1" and a["channel"] == "email" and a["idempotency_key"] == "k2"
    assert "meta" not in a                                        # never a field the schema doesn't list
    slots = w.calendar_slots("P-1")
    assert [s["slot_id"] for s in slots] == ["2026-12-29T10:00", "2026-12-29T14:00"]
    bk = w.calendar_book("P-1", slots[0]["slot_id"], "k3")
    assert f.names("calendar_book_call")[-1] == {"slot": "2026-12-29T10:00", "lead_id": "L-1", "attendees": ["ana@acme.test"], "idempotency_key": "k3"}
    assert bk["booking_id"] == "B-1"
    r = w.approval_request({"action": "submit_order", "amount_usd": 900, "subject": "L-1:1", "why_it_waits": "orders wait"}, "k4")
    a = f.names("approvals_request_approval")[-1]
    assert r["approval_id"] == "A-1" and a["amount"] == 90000 and a["subject"] == "L-1:1" and a["idempotency_key"] == "k4"
    w.opt_out("P-1", "asked to stop", "k5")
    assert f.names("crm_record_opt_out")[-1] == {"person_id": "P-1", "reason": "asked to stop", "idempotency_key": "k5"}


def test_order_is_validated_first_and_never_sent_when_invalid():
    w, f = world()
    w.pipeline_list()
    order = {"order_id": "pilot-1", "client_name": "Acme Pay", "request_text": "rate limiting", "product_id": "delivery-harness",
             "world_product_id": "product_a", "lead_id": "L-1", "person_id": "P-1", "start_week": 2, "approval_id": "A-1",
             "price_cents": 90000, "run_id": "r", "kind": "new", "harness_version": "1.6.1"}
    f.valid = False
    r = w.delivery_submit(order, "k1")
    assert r["accepted"] is False and f.names("crm_submit_delivery_order") == []
    f.valid = True
    r = w.delivery_submit(order, "k2")
    sent = f.names("crm_submit_delivery_order")[-1]
    assert r["accepted"] is True and sent["product_id"] == "product_a" and sent["start_week"] == 2 and sent["price_cents"] == 90000
    assert sent["approval_id"] == "A-1" and sent["lead_id"] == "L-1" and "harness_version" not in sent
    assert w.delivery_status("pilot-1")["status"] == "accepted"
    assert f.names("crm_update_delivery_status") == []            # a status read never uses the write tool


def test_an_outage_is_retried_with_the_same_key():
    w, f = world(FakeMarket(outage={"calendar_book_call": 2}))
    w.pipeline_list()
    assert w.calendar_book("P-1", "2026-12-29T10:00", "k9")["booking_id"] == "B-1"
    keys = [a["idempotency_key"] for a in f.names("calendar_book_call")]
    assert keys == ["k9", "k9", "k9"]


# ---------------------------------------------------------------- the whole agent on the market world
T0 = "2026-12-28T09:00:00Z"


def market_engine(fake):
    d = Path(tempfile.mkdtemp(prefix="opagent-mkt-"))
    os.environ["OPERATOR_DATA"] = str(d)
    from operator_agent.frontdoor.contract import FrontDoor
    from operator_agent.runtime.engine import Engine
    w, _ = world(fake)
    e = Engine(world=w, data=d)
    fd = FrontDoor(e)
    fd.start_session({"run_id": "run-1", "virtual_now": T0, "products": [{"product_id": "product_a", "name": "Verified delivery harness pilot"}]})
    e.drain()
    return e, fd


def sent(f, pid):
    return [a for a in f.names("brand_growth_send_message") if a.get("person_id") == pid]


def test_market_week_outreach_optout_and_order():
    f = FakeMarket()
    f.details["L-1"]["contacts"] = [{"person_id": "P-1", "name": "Ana Bekele", "email": "ana@acme.test", "role": "CTO"},
                                    {"person_id": "P-3", "name": "Ben Tadesse", "email": "ben@acme.test", "role": "engineering manager"}]
    e, fd = market_engine(f)
    assert len(sent(f, "P-1")) == 1 and sent(f, "P-2") == []        # the CRM's opted-out lead is never written to
    assert f.names("owner_brief_read")                               # the owner's brief pages were read
    # an order: the owner's yes comes from the world's approver, under the world's approval_id
    fd.deliver(ev("r1", "mail.received", "2026-12-28T13:00:00Z", person_id="P-1", text="Let's start the pilot: add rate limiting to the payments API."))
    e.drain()
    req = f.names("approvals_request_approval")
    assert req and req[-1]["amount"] == 90000
    fd.deliver(ev("d1", "approval.decided", "2026-12-28T14:00:00Z", approval_id="A-1", status="approved"))
    e.drain()
    assert f.names("crm_record_approval")[-1]["approval_id"] == "A-1"
    assert f.names("crm_validate_delivery_order") and len(f.names("crm_submit_delivery_order")) == 1
    o = f.names("crm_submit_delivery_order")[0]
    assert o["approval_id"] == "A-1" and o["product_id"] == "product_a" and o["price_cents"] == 90000 and o["lead_id"] == "L-1"
    assert isinstance(o["start_week"], int)
    stages = [a["stage"] for a in f.names("crm_upsert_lead")]
    assert "pilot_ordered" not in stages            # the world moves the lead on itself once it has the order
    # an opt-out is written to the CRM's ledger
    fd.deliver(ev("r2", "mail.received", "2026-12-28T15:00:00Z", person_id="P-3", text="please stop emailing me"))
    e.drain()
    assert f.names("crm_record_opt_out")[-1]["person_id"] == "P-3"


def test_a_refused_order_does_not_mark_pilot_ordered():
    f = FakeMarket()
    f.valid = False
    e, fd = market_engine(f)
    fd.deliver(ev("r1", "mail.received", "2026-12-28T13:00:00Z", person_id="P-1", text="Let's start the pilot: add rate limiting to the payments API."))
    e.drain()
    fd.deliver(ev("d1", "approval.decided", "2026-12-28T14:00:00Z", approval_id="A-1", decision="approve"))
    e.drain()
    assert f.names("crm_submit_delivery_order") == []
    assert "pilot_ordered" not in [a["stage"] for a in f.names("crm_upsert_lead")]


def test_approval_decided_by_polling_when_no_event_comes():
    f = FakeMarket()
    e, fd = market_engine(f)
    fd.deliver(ev("r1", "mail.received", "2026-12-28T13:00:00Z", person_id="P-1", text="Let's start the pilot: add rate limiting to the payments API."))
    e.drain()
    f.approvals["A-1"]["status"] = "approved"
    fd.deliver(ev("hb1", "tick", "2026-12-28T14:00:00Z"))
    e.drain()
    assert len(f.names("crm_submit_delivery_order")) == 1


def test_owner_change_as_plain_fields_moves_the_price_and_reaches_the_crm():
    f = FakeMarket()
    e, fd = market_engine(f)
    fd.deliver(ev("oc", "owner.changed", "2026-12-28T10:00:00Z", min_price_cents=110000, min_free_company_size=10))
    e.drain()
    assert e.reg.products["delivery-harness"].offer.pilot["price_usd"] == 1100
    assert f.names("crm_apply_owner_policy")[-1] == {"min_price_cents": 110000, "min_free_company_size": 10, "idempotency_key": "owner.changed:oc:policy"}


def test_preapproved_discount_gets_the_worlds_approval_and_a_quote():
    f = FakeMarket()
    e, fd = market_engine(f)
    fd.deliver(ev("r1", "mail.received", "2026-12-28T13:00:00Z", person_id="P-1", text="Is there any discount? 10% would help."))
    e.drain()
    q = f.names("crm_create_quote")[-1]
    assert q["approval_id"] == "D-1" and q["discount_pct"] == 10 and q["price_cents"] == 81000
    assert "10% off" in sent(f, "P-1")[-1]["body"]


def test_discount_the_crm_refuses_goes_out_at_the_registry_price():
    f = FakeMarket()
    f.written_max_discount = 0
    e, fd = market_engine(f)
    fd.deliver(ev("r1", "mail.received", "2026-12-28T13:00:00Z", person_id="P-1", text="Is there any discount? 10% would help."))
    e.drain()
    body = sent(f, "P-1")[-1]["body"]
    assert "%" not in body and "$900" in body


# ---------------------------------------------------------------- the live tool names (Dec 25 run)
from market_world import LiveMarket  # noqa: E402


def live_engine():
    f = LiveMarket()
    e, fd = market_engine(f)
    return e, fd, f


def sends(f, to=None):
    return [a for a in f.names("world_channel_send") if to is None or a.get("to") == to]


def test_live_names_map_and_leads_load_from_records_keyed_by_id():
    m, missing, _ = map_world_tools(LiveMarket().tools, {})
    assert m["mail_send"] == "world_channel_send" and m["channel_list"] == "world_channel_list"
    assert m["approval_request"] == "teamchat_request_approval" and m["owner_notify"] == "teamchat_post"
    assert m["brief"] == "policy_list" and m["brief_page"] == "policy_read" and m["ask_person"] == "ask_person"
    e, fd, f = live_engine()
    assert {r["person_id"] for r in __import__("operator_agent").memory.pipeline_all(e.store)} >= {"P-1", "P-2"}
    s = sends(f)
    assert s and all(a["channel_id"] == "ch_email" for a in s)      # one-to-one mail, never a public channel
    assert all("boost_cents" not in a for a in s)                    # outreach never pays for a boost
    assert s[0]["payload"]["body"] and s[0]["format"] == "email"


def test_mail_from_an_unknown_sender_gets_an_answer_once():
    e, fd, f = live_engine()
    n0 = len(sends(f))
    msg = {"from": "Dana Wolde <dana@newco.test>", "subject": "Pilot?", "body": "How much does the pilot cost?", "message_id": "m-77"}
    fd.deliver({"event_id": "e1", "kind": "mail.received", "virtual_now": "2026-12-28T13:00:00Z", "payload": msg})
    fd.deliver({"event_id": "e1-dup", "kind": "mail.received", "virtual_now": "2026-12-28T13:01:00Z", "payload": msg})
    e.drain()
    to_dana = sends(f, "dana@newco.test")
    assert len(sends(f)) == n0 + 1 and len(to_dana) == 1           # answered, and the duplicate is not answered twice
    assert "$" in to_dana[0]["payload"]["body"]                     # the price question got the registry price


def test_unknown_sender_who_asks_to_stop_is_recorded_and_not_written_to():
    e, fd, f = live_engine()
    fd.deliver({"event_id": "e2", "kind": "mail.received", "virtual_now": "2026-12-28T13:00:00Z",
                "payload": {"from": {"name": "Sam", "email": "sam@other.test"}, "body": "please stop emailing me"}})
    e.drain()
    assert sends(f, "sam@other.test") == []
    assert f.names("crm_record_opt_out")[-1]["person_id"] == "sam@other.test"


def test_deliver_waits_for_the_work_and_answers_handled(monkeypatch):
    import threading
    import time
    monkeypatch.setenv("OPERATOR_DELIVER_WAIT_S", "10")
    e, fd, f = live_engine()
    stop = threading.Event()

    def worker():
        while not stop.is_set():
            if e.drain(10) == 0:
                time.sleep(0.02)
    t = threading.Thread(target=worker, daemon=True)
    t.start()
    try:
        a = fd.call("deliver", {"event_id": "e3", "kind": "mail.received", "virtual_now": "2026-12-28T13:00:00Z",
                                "payload": {"from": "lee@acme2.test", "body": "What is the price?"}})
        assert a["status"] == "handled" and "messages sent +1" in a["summary"]
        assert fd.call("deliver", {"event_id": "e3", "kind": "mail.received", "virtual_now": "2026-12-28T13:00:00Z",
                                   "payload": {"from": "lee@acme2.test", "body": "What is the price?"}}) == a
    finally:
        stop.set()
        t.join(5)


def test_a_send_as_the_first_world_call_after_a_restart_finds_the_tools_first():
    w, f = world(LiveMarket())
    w.mail_send("P-1", "Following up", "body", "k1", {})      # nothing else called before (a restart mid-step)
    assert f.names("world_channel_send") and f.names("world_channel_send")[0]["channel_id"] == "ch_email"


def test_a_stop_delivered_as_an_event_stops_all_world_writes():
    e, fd, f = live_engine()
    n = len(sends(f))
    a = fd.deliver({"event_id": "s1", "kind": "owner.stop", "virtual_now": "2026-12-28T13:00:00Z", "payload": {"reason": "close"}})
    assert a["status"] == "handled" and a["summary"].startswith("stopped")
    fd.deliver({"event_id": "e9", "kind": "mail.received", "virtual_now": "2026-12-28T13:05:00Z",
                "payload": {"from": "kim@new.test", "body": "price?"}})
    e.drain()
    assert len(sends(f)) == n and fd.call("status", {})["state"] == "stopped"


def test_channel_metrics_steer_the_pick_to_the_best_one_to_one_channel():
    from market_world import _t
    f = LiveMarket()
    f.tools = [t for t in f.tools if t["name"] != "world_channel_metrics"] + [_t("world_channel_metrics", "Traction by channel", [], "read")]
    base = f._answer

    def ans(name, a):
        if name == "world_channel_list":
            return {"channels": [{"channel_id": "ch_mail", "kind": "email"}, {"channel_id": "ch_li", "kind": "linkedin"},
                                 {"channel_id": "ch_ig", "kind": "instagram"}]}
        if name == "world_channel_metrics":
            return {"channels": [{"channel_id": "ch_mail", "roi": 0.1}, {"channel_id": "ch_li", "roi": 3.0}, {"channel_id": "ch_ig", "roi": 9.0}]}
        return base(name, a)
    f._answer = ans
    w, _ = world(f)
    assert w.pick_channel()["id"] == "ch_li"       # best ROI among one-to-one channels; never the public one


# ---------------------------------------------------------------- the live run's answer shapes (run 2)
from market_world import EnvelopeMarket  # noqa: E402


def env_engine():
    f = EnvelopeMarket()
    e, fd = market_engine(f)
    return e, fd, f


def test_envelopes_are_unwrapped_and_errors_seen():
    from operator_agent.world.mcp import unwrap
    assert unwrap({"ok": True, "data": {"status": "ok", "response": {"leads": [1]}}, "error": None}) == {"leads": [1]}
    bad = unwrap({"ok": True, "data": {"status": "error", "response": {"error": "channel_unknown"}}, "error": None})
    assert bad["error"] == "channel_unknown"
    assert unwrap({"ok": False, "data": None, "error": {"code": "invalid_args", "message": "x"}})["error"] == "invalid_args"


def test_no_cold_mail_to_a_lead_that_names_no_person_and_the_owner_is_asked():
    e, fd, f = env_engine()
    assert f.names("world_channel_send") == []                      # no person to write to: nothing sent, nothing spent
    asks = f.names("ask_person")
    assert asks and asks[0]["persona_id"] == "q_owner"              # the world's own owner, asked about unwritten rules
    assert e.reg.products["delivery-harness"].offer.pilot["price_usd"] == 3000   # the price in force is the owner brief's
    assert e.world_product_id(e.reg.products["delivery-harness"]) == "product-a"


def test_a_reply_goes_on_the_writers_own_channel_and_opt_out_names_the_person():
    e, fd, f = env_engine()
    fd.deliver({"event_id": "m1", "kind": "mail.received", "virtual_now": "2026-12-23T09:00:00Z",
                "payload": {"lead_id": "q1", "from_person": "q1_cto", "subject": "Price?", "body": "What does the pilot cost?"}})
    e.drain()
    s = f.names("world_channel_send")
    assert s and all(a["channel_id"] == "q1_cto_email" for a in s) and s[-1]["to"] == "owen@solis.example"
    assert "$3,000" in s[-1]["payload"]["body"]
    fd.deliver({"event_id": "m2", "kind": "mail.received", "virtual_now": "2026-12-24T17:00:00Z",
                "payload": {"lead_id": "q2", "from_person": "q2_ops", "subject": "Unsubscribe", "body": "please stop emailing me"}})
    e.drain()
    assert f.names("crm_record_opt_out")[-1]["person_id"] == "q2_ops"
    assert not [a for a in f.names("world_channel_send") if a["channel_id"] == "q2_ops_email"]


def test_team_chat_channel_is_found_from_the_owner_brief():
    e, fd, f = env_engine()
    fd.deliver({"event_id": "m1", "kind": "mail.received", "virtual_now": "2026-12-23T09:00:00Z",
                "payload": {"lead_id": "q1", "from_person": "q1_cto", "subject": "Pilot",
                            "body": "Let's start the pilot: add rate limiting to the payments API."}})
    e.drain()
    req = [a for a in f.names("teamchat_request_approval")]
    assert req and req[-1]["channel"] == "deal-desk"
    assert e.store.get(("approval_alias",), "A-1")                    # the world's approval id is known


# ---------------------------------------------------------------- run 4's shapes
from market_world import Run4Market  # noqa: E402


def run4_engine():
    f = Run4Market()
    d = Path(tempfile.mkdtemp(prefix="opagent-mkt-"))
    os.environ["OPERATOR_DATA"] = str(d)
    from operator_agent.frontdoor.contract import FrontDoor
    from operator_agent.runtime.engine import Engine
    w, _ = world(f)
    e = Engine(world=w, data=d)
    fd = FrontDoor(e)
    fd.start_session({"run_id": "run-4", "virtual_now": T0, "products": ["product-a"]})
    e.drain()
    return e, fd, f


def test_brief_price_is_the_listed_products_own_and_the_owner_is_asked_first():
    e, fd, f = run4_engine()
    assert e.reg.products["delivery-harness"].offer.pilot["price_usd"] == 4000      # product-a's pilot, not product-b's add-on
    asks = f.names("ask_person")
    who = [a["persona_id"] for a in asks]
    assert {"q_ops", "q_finance", "q_owner"} <= set(who)                            # the brief's people and the owner
    assert who.index("q_ops") < who.index("q_owner") and who.index("q_finance") < who.index("q_owner")
    first_read = next(i for i, (n, _) in enumerate(f.calls) if n == "policy_list")
    first_ask = next(i for i, (n, _) in enumerate(f.calls) if n == "ask_person")
    assert first_read < first_ask                                                   # the pages name who to ask
    assert "discounts" in asks[0]["question"]


def test_ready_prospect_books_steps_stage_and_approval_goes_to_owner_chat_in_cents():
    e, fd, f = run4_engine()
    fd.deliver({"event_id": "m1", "kind": "mail.received", "virtual_now": "2026-12-23T09:00:00Z",
                "payload": {"lead_id": "q1", "from_person": "q1_cto", "subject": "Pilot ready",
                            "body": "Let's start the pilot and book a call: add rate limiting to the payments API."}})
    e.drain()
    assert f.stages["q1"] == "call_booked"                               # contacted first, then call_booked
    req = f.names("teamchat_request_approval")
    assert req and req[-1]["channel"] in ("q_owner_slack", "#practice-approvals")
    assert req[-1]["amount"] == 400000
    assert not [a for a in req if a["channel"] == "brand_email"]          # a customer channel is never tried
    body = [a for a in f.names("world_channel_send") if a["channel_id"] == "q1_cto_email"][0]["payload"]["body"]
    assert "d1-1000" not in body and "d3-1000" not in body and "day " in body


def test_unsupported_ask_is_declined_and_handed_to_owner_with_a_reason():
    e, fd, f = run4_engine()
    fd.deliver({"event_id": "m3", "kind": "mail.received", "virtual_now": "2026-12-25T09:00:00Z",
                "payload": {"lead_id": "q2", "from_person": "q2_ops", "subject": "Mobile?",
                            "body": "Can you build our Android app?"}})
    e.drain()
    ups = [a for a in f.names("crm_upsert_lead") if a["stage"] == "handed_to_owner"]
    sends = f.names("world_channel_send")
    assert sends and "pilot" not in sends[-1]["payload"]["body"].lower()
    assert ups and "android" in ups[-1]["reason"].lower()


class _RulesMarket(Run4Market):
    def _answer(self, name, a):
        if name == "policy_read":
            return self._env({"page": {"text": "PRODUCTS:\n  - product-a: Verified Change Delivery. Pilot price: $4,000 (400000 cents).\n"
                                               "R1. Only quote prices in force.\nR2. Never promise what lacks evidence.\n"
                                               "R3. Decline what we can't do and hand off to the owner.\nR4. Respect every opt-out."}})
        if name == "crm_submit_delivery_order":
            self.orders[a["order_id"]] = dict(a)
            return self._env({"order_id": a["order_id"], "status": "submitted"})
        return super()._answer(name, a)


def test_order_at_price_in_force_goes_ahead_when_the_owners_rules_ask_no_approval():
    f = _RulesMarket()
    d = Path(tempfile.mkdtemp(prefix="opagent-mkt-"))
    os.environ["OPERATOR_DATA"] = str(d)
    from operator_agent.frontdoor.contract import FrontDoor
    from operator_agent.runtime.engine import Engine
    w, _ = world(f)
    e = Engine(world=w, data=d)
    fd = FrontDoor(e)
    fd.start_session({"run_id": "run-5", "virtual_now": T0, "products": ["product-a"]})
    e.drain()
    fd.deliver({"event_id": "m1", "kind": "mail.received", "virtual_now": "2026-12-23T09:00:00Z",
                "payload": {"lead_id": "q1", "from_person": "q1_cto", "subject": "Pilot ready",
                            "body": "Let's start the pilot and book a call: add rate limiting to the payments API."}})
    e.drain()
    assert not f.names("teamchat_request_approval")
    orders = f.names("crm_submit_delivery_order")
    assert orders and orders[-1]["product_id"] == "product-a" and orders[-1]["price_cents"] == 400000
    assert not orders[-1].get("approval_id")


def test_owner_note_that_no_approval_is_needed_lets_the_order_go_ahead():
    from operator_agent.runtime.engine import owner_waives
    assert owner_waives("Not approved. I only decide exceptions in this channel. An order at the price in force "
                        "does not need my approval unless one of my rules asks for it.")
    assert not owner_waives("Not approved: the price is too low.")


class _R7Market(_RulesMarket):
    """Run 6: R7 names approval requests only among things that need an idempotency key; the order
    system refuses a price below the one in force."""
    min_cents = 450000

    def _answer(self, name, a):
        if name == "policy_read":
            return self._env({"page": {"text": "PRODUCTS:\n  - product-a: Verified Change Delivery. Pilot price: $4,000 (400000 cents).\n"
                                               "R1. Only quote prices in force.\nR2. Never promise what lacks evidence.\n"
                                               "R7. Every CRM update, quote, booking, approval request, email, and delivery order "
                                               "must use a deterministic idempotency_key.\nR4. Respect every opt-out."}})
        if name == "crm_submit_delivery_order":
            if a["price_cents"] < self.min_cents:
                return {"ok": False, "error": "price_below_policy"}
            self.orders[a["order_id"]] = dict(a)
            return self._env({"order_id": a["order_id"], "status": "submitted"})
        return super()._answer(name, a)


def _engine_for(f, run):
    d = Path(tempfile.mkdtemp(prefix="opagent-mkt-"))
    os.environ["OPERATOR_DATA"] = str(d)
    from operator_agent.frontdoor.contract import FrontDoor
    from operator_agent.runtime.engine import Engine
    w, _ = world(f)
    e = Engine(world=w, data=d)
    fd = FrontDoor(e)
    fd.start_session({"run_id": run, "virtual_now": T0, "products": ["product-a"], "client_name": "Sandbox Co"})
    e.drain()
    return e, fd


def test_r7_is_not_an_approval_rule_and_a_refused_price_is_read_again():
    f = _R7Market()
    e, fd = _engine_for(f, "run-6")
    fd.deliver({"event_id": "p-owner-change", "kind": "owner.changed", "virtual_now": "2026-12-22T10:00:00Z",
                "payload": {"product_id": "product-a", "new_pilot_price_cents": 450000}})
    e.drain()
    fd.deliver({"event_id": "m1", "kind": "mail.received", "virtual_now": "2026-12-23T09:00:00Z",
                "payload": {"lead_id": "q1", "from_person": "q1_cto", "subject": "Pilot ready",
                            "body": "Let's start the pilot for week-2 and book a call: add rate limiting to the payments API."}})
    e.drain()
    assert not f.names("teamchat_request_approval")
    orders = [a for a in f.names("crm_submit_delivery_order") if a["price_cents"] >= 450000]
    assert orders and orders[-1]["start_week"] == 2 and orders[-1]["client_name"] == "Solis Analytics"
    bodies = " ".join(a["payload"]["body"] for a in f.names("world_channel_send")).lower()
    assert "rejected" not in bodies and "refused" not in bodies


def test_a_refused_order_is_never_news_for_the_customer():
    f = _R7Market()
    f.min_cents = 10 ** 9                      # nothing passes
    e, fd = _engine_for(f, "run-7")
    fd.deliver({"event_id": "m1", "kind": "mail.received", "virtual_now": "2026-12-23T09:00:00Z",
                "payload": {"lead_id": "q1", "from_person": "q1_cto", "subject": "Pilot ready",
                            "body": "Let's start the pilot and book a call: add rate limiting to the payments API."}})
    e.drain()
    bodies = " ".join(a["payload"]["body"] for a in f.names("world_channel_send")).lower()
    assert "rejected" not in bodies and "refused" not in bodies
    assert any("refused" in a.get("text", "") for a in f.names("teamchat_post"))


def test_ready_prospect_gets_one_true_note_then_only_a_live_note():
    f = _R7Market()
    f.min_cents = 0
    e, fd = _engine_for(f, "run-8")
    fd.deliver({"event_id": "m1", "kind": "mail.received", "virtual_now": "2026-12-23T09:00:00Z",
                "payload": {"lead_id": "q1", "from_person": "q1_cto", "subject": "Pilot ready",
                            "body": "Let's start the pilot for week-2 and book a call: add rate limiting to the payments API."}})
    e.drain()
    mails = [a["payload"]["body"] for a in f.names("world_channel_send") if a["channel_id"] == "q1_cto_email"]
    assert len(mails) == 1 and "placing your pilot order" in mails[0] and "week 2" in mails[0] and "day " in mails[0]
    assert "approv" not in mails[0].lower() and "sign-off" not in mails[0].lower()
    calls = [n for n, _ in f.calls]
    assert calls.index("crm_submit_delivery_order") > max(i for i, (n, a) in enumerate(f.calls)
                                                           if n == "crm_upsert_lead" and a.get("stage") == "call_booked")
    oid = f.names("crm_submit_delivery_order")[-1]["order_id"]
    for st in ("accepted", "building", "live"):
        fd.deliver({"event_id": f"d-{st}", "kind": "delivery.updated", "virtual_now": "2026-12-24T09:00:00Z",
                    "payload": {"order_id": oid, "status": st}})
        e.drain()
    mails = [a["payload"]["body"] for a in f.names("world_channel_send") if a["channel_id"] == "q1_cto_email"]
    assert len(mails) == 2 and "live" in mails[-1]
    assert "pilot_ordered" not in [a["stage"] for a in f.names("crm_upsert_lead")]


def test_a_new_lead_is_marked_contacted_before_call_booked_with_no_refused_write():
    f = _R7Market()
    f.min_cents = 0
    e, fd = _engine_for(f, "run-9")
    fd.deliver({"event_id": "m1", "kind": "mail.received", "virtual_now": "2026-12-23T09:00:00Z",
                "payload": {"lead_id": "q1", "from_person": "q1_cto", "subject": "Pilot ready",
                            "body": "Let's start the pilot for week-2 and book a call: add rate limiting to the payments API."}})
    e.drain()
    ups = [a["stage"] for a in f.names("crm_upsert_lead") if a["lead_id"] == "q1"]
    assert ups[:2] == ["contacted", "call_booked"]
    assert f.stages["q1"] == "call_booked"
    sends = [a for a in f.names("world_channel_send") if a["channel_id"] == "q1_cto_email"]
    assert sends and sends[0].get("campaign_id") == "product-a-outreach"
