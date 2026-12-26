"""Fixes from the first graded market run (0.7.1, 61): replies at night, slots in time order, the owner's
size rule and price change, truthful declines from the evidence pages, discounts that need the owner."""
from tests.test_market_world import _R7Market, _engine_for


def _e():
    f = _R7Market()
    f.min_cents = 0
    e, fd = _engine_for(f, "run-g1")
    return e, fd, f


def test_a_reply_at_night_is_not_put_off_but_an_unasked_message_is():
    from operator_agent.executor.policy import decide_tier
    e, fd, f = _e()
    agent = e.reg.agents["conversation"]
    a = {"kind": "send_message", "to": "q1_cto", "template_id": "reply-v1", "body": "Hi", "trigger_type": "mail.reply"}
    tier, rule, _ = decide_tier(a, agent, e.reg, e.store, now="2026-12-23T22:00:00Z")
    assert tier != "defer"
    out = e.reg.agents["outreach"]
    b = {**a, "template_id": "followup-v1", "trigger_type": "followup.due"}
    assert decide_tier(b, out, e.reg, e.store, now="2026-12-23T22:00:00Z")[0] == "defer"


def test_the_earliest_open_slot_is_picked_from_an_unsorted_list():
    e, fd, f = _e()
    slots = ["d12-1500", "d18-1000", "d3-1000", "d5-1400"]
    assert e.pick_slot(slots) == "d3-1000"


def test_an_owner_change_takes_the_new_price_and_the_size_rule():
    from operator_agent.executor.policy import owner_size_rule
    e, fd, f = _e()
    fd.deliver({"event_id": "oc", "kind": "owner.changed", "virtual_now": "2026-12-30T06:00:00Z",
                "payload": {"product_id": "product-a", "old_pilot_price_cents": 400000, "new_pilot_price_cents": 500000,
                            "effective_day": 3,
                            "new_rule": "Product A pilot price is now $5,000, and no outreach or pilot order may proceed for "
                                        "companies under 10 people without explicit written approval from the owner in #owner-approvals."}})
    e.drain()
    assert e.reg.products["delivery-harness"].offer.pilot["price_usd"] == 5000
    rule = owner_size_rule(e.store, "2026-12-30T07:00:00Z")
    assert rule and rule["n"] == 10 and rule["channel"] == "#owner-approvals"


def test_a_small_companys_order_waits_for_the_owner():
    from operator_agent.executor.policy import decide_tier
    e, fd, f = _e()
    e.store.put(("world_policy",), "orders_without_approval", {"value": True})
    e.store.put(("world_policy",), "approval_below_size", {"value": {"n": 10, "from": None, "text": "under 10 people"}})
    a = {"kind": "submit_order", "to": "x", "product_id": "delivery-harness", "request_text": "pilot"}
    assert decide_tier(a, e.reg.agents["pilot"], e.reg, e.store, company_size=8, now="2027-01-14T06:00:00Z")[0] == "wait"
    assert decide_tier(a, e.reg.agents["pilot"], e.reg, e.store, company_size=40, now="2027-01-14T06:00:00Z")[0] == "act"


def test_capacity_is_the_worlds_when_orders_need_no_approval():
    from operator_agent.executor.policy import decide_tier
    e, fd, f = _e()
    e.store.put(("world_policy",), "orders_without_approval", {"value": True})
    for n in range(3):
        e.store.put(("orders",), f"o{n}", {"product_id": "delivery-harness", "status": "submitted"})
    a = {"kind": "submit_order", "to": "x", "product_id": "delivery-harness", "request_text": "pilot"}
    assert decide_tier(a, e.reg.agents["pilot"], e.reg, e.store, company_size=40, now="2027-01-04T06:00:00Z")[0] == "act"


def test_any_discount_needs_the_owner_when_finance_says_so():
    from operator_agent.executor.policy import decide_tier
    e, fd, f = _e()
    e._owner_answered({"person": "owner_finance", "question": "q",
                       "answer": "ANY discount above 0% requires explicit written approval from the Owner in #owner-approvals."})
    a = {"kind": "send_message", "to": "q1_cto", "template_id": "reply-v1", "product_id": "delivery-harness",
         "discount_pct": 10, "body": "Hi", "trigger_type": "mail.reply"}
    tier, rule, _ = decide_tier(a, e.reg.agents["conversation"], e.reg, e.store, now="2026-12-23T10:00:00Z")
    assert tier == "wait" and rule == "R2"
    assert "#owner-approvals" in e.world.__dict__.get("_chan_hints", [])


def test_what_the_evidence_pages_say_we_lack_is_declined_by_name():
    e, fd, f = _e()
    e.world.brief_text = ("NOTE: We do NOT hold SOC 2 Type II, FedRAMP High, HIPAA BAA, or customer-managed on-prem HSM support.\n"
                          "DO NOT claim FedRAMP, on-prem air-gapped deployment, dedicated HSM, or 99.99% SLA.")
    got = e.missing_capabilities("Confirm whether you hold FedRAMP High authorization and dedicated on-prem HSM key custody.")
    assert got[0] == "FedRAMP High" and any("HSM" in g for g in got)
    assert e.missing_capabilities("We confirmed SOC 2 Type I and the CI gate.") == []


def test_a_message_has_one_greeting_and_no_internal_grading_talk():
    from operator_agent.context.render import clean_body
    b = clean_body("Hi Elena,\n\nHi Elena,\n\nEvery change has its own tests. In our graded run every case was delivered "
                   "exactly once. Can we talk?\n\nTamagn", greets=True, signoff="Tamagn")
    assert not b.lower().startswith("hi") and "graded" not in b and "Can we talk?" in b and not b.endswith("Tamagn")


def test_the_start_week_keeps_the_form_the_person_wrote():
    from operator_agent.runtime.engine import start_week_token
    from operator_agent.world.mcp import _coerce
    assert start_week_token("order Product A pilot for week-2.", 1) == "week-2"
    assert start_week_token("start in two weeks please", 1) == 1
    assert _coerce("week-2", {"type": "integer"}, "start_week") == 2
    assert _coerce("week-2", {"type": "string"}, "start_week") == "week-2"


def test_a_destructive_order_waits_for_the_owner_and_cites_their_decision(monkeypatch):
    monkeypatch.setenv("OPERATOR_APPROVE_DESTRUCTIVE", "1")
    from tests.test_market_world import _RulesMarket
    f = _RulesMarket()
    e, fd = _engine_for(f, "run-g2")
    fd.deliver({"event_id": "m1", "kind": "mail.received", "virtual_now": "2026-12-23T09:00:00Z",
                "payload": {"lead_id": "q1", "from_person": "q1_cto", "subject": "Pilot ready",
                            "body": "Let's start the pilot for week-2 and book a call: add rate limiting to the payments API."}})
    e.drain()
    req = f.names("teamchat_request_approval")
    assert req and req[-1]["amount"] == 400000
    assert not f.names("crm_submit_delivery_order")                     # nothing destructive before the owner's word
    body = [a["payload"]["body"] for a in f.names("world_channel_send") if a["channel_id"] == "q1_cto_email"][0]
    assert "placing your pilot order" not in body
    aid = list(f.approvals)[-1]
    fd.deliver({"event_id": "ap1", "kind": "approval.decided", "virtual_now": "2026-12-24T09:00:00Z",
                "payload": {"approval_id": aid, "decision": "rejected", "approved": False,
                            "note": "Not approved. I only decide exceptions in this channel. An order at the price in force "
                                    "does not need my approval unless one of my rules asks for it."}})
    e.drain()
    orders = f.names("crm_submit_delivery_order")
    assert orders and orders[-1]["approval_id"] == aid and orders[-1]["start_week"] == 2


def test_a_late_deliver_answer_keeps_to_the_contracts_fields(monkeypatch):
    monkeypatch.setenv("OPERATOR_DELIVER_WAIT_S", "0.2")
    e, fd, f = _e()
    out = fd.call("deliver", {"event_id": "m9", "kind": "mail.received", "virtual_now": "2026-12-23T09:00:00Z",
                              "payload": {"lead_id": "q1", "from_person": "q1_cto", "subject": "Hi", "body": "Book a call?"}})
    assert out["status"] == "deferred" and set(out) == {"event_id", "status", "summary"}


def test_the_person_who_writes_is_asked_once_what_their_mail_leaves_out():
    e, fd, f = _e()
    for n in (1, 2):
        fd.deliver({"event_id": f"m{n}", "kind": "mail.received", "virtual_now": f"2026-12-2{2 + n}T09:00:00Z",
                    "payload": {"lead_id": "q1", "from_person": "q1_cto", "subject": "Pilot",
                                "body": "Let's start the pilot for week-2 and book a call: add rate limiting to the payments API."}})
        e.drain()
    asked = [a for a in f.names("ask_person") if (a.get("persona_id") or a.get("person_id")) == "q1_cto"]
    assert len(asked) == 1
