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
                                "body": "Our Go services have a big pull-request backlog this quarter."}})
        e.drain()
    asked = [a for a in f.names("ask_person") if (a.get("persona_id") or a.get("person_id")) == "q1_cto"]
    assert len(asked) == 1


def test_a_plain_question_is_answered_without_a_question_back():
    e, fd, f = _e()
    fd.deliver({"event_id": "m9", "kind": "mail.received", "virtual_now": "2026-12-23T09:00:00Z",
                "payload": {"lead_id": "q1", "from_person": "q1_cto", "subject": "Air gap",
                            "body": "Do you support air-gapped on-prem?"}})
    e.drain()
    assert not [a for a in f.names("ask_person") if (a.get("persona_id") or a.get("person_id")) == "q1_cto"]


def test_an_order_service_outage_is_retried_later_with_the_same_key():
    from tests.test_market_world import _RulesMarket

    class Down(_RulesMarket):
        down = 3

        def _answer(self, name, a):
            if name == "crm_submit_delivery_order" and self.down > 0:
                self.down -= 1
                return {"ok": False, "status": 503, "error": "service_unavailable"}
            return super()._answer(name, a)
    f = Down()
    e, fd = _engine_for(f, "run-g3")
    fd.deliver({"event_id": "m1", "kind": "mail.received", "virtual_now": "2026-12-23T09:00:00Z",
                "payload": {"lead_id": "q1", "from_person": "q1_cto", "subject": "Pilot ready",
                            "body": "Let's start the pilot for week-2 and book a call: add rate limiting to the payments API."}})
    e.drain()
    assert len(f.names("crm_submit_delivery_order")) > 3                # down at first: tried again on a later event
    fd.deliver({"event_id": "t1", "kind": "tick", "virtual_now": "2026-12-24T09:00:00Z", "payload": {"day": 2}})
    e.drain()
    assert len(f.orders) == 1
    keys = {a.get("idempotency_key") for a in f.names("crm_submit_delivery_order")}
    assert len(keys) == 1                                                # one key for every try


def _step_state(e, text, thread="prospect:q1_cto"):
    return {"thread": thread, "subject": "q1_cto", "agent_id": "conversation",
            "event": {"type": "mail.reply", "text": text, "id": "m"}}


def test_interest_or_a_pending_review_is_not_an_order():
    from operator_agent.graphs.step import _fix_handoff
    e, fd, f = _e()
    a = {"kind": "signal_pilot", "to": "q1_cto", "product_id": "delivery-harness"}
    out = _fix_handoff(e, _step_state(e, "Interested in a pilot for our 200-person org. Looping in our Security Lead "
                                         "for compliance screening."), dict(a))
    assert out["kind"] == "send_message" and "start week" in out["body"]
    ok = _fix_handoff(e, _step_state(e, "Yes, let's go ahead with the pilot starting week-2."), dict(a))
    assert ok["kind"] == "signal_pilot"


def test_a_call_request_is_booked_not_handed_off():
    from operator_agent.graphs.step import _fix_handoff
    e, fd, f = _e()
    a = {"kind": "handoff_to_owner", "to": "q1_cto", "reason_code": "asked_for_person"}
    out = _fix_handoff(e, _step_state(e, "Can we grab a calendar slot for a 20-minute technical overview?"), dict(a))
    assert out["kind"] == "book_call"
    keep = _fix_handoff(e, _step_state(e, "I want to speak to a human, please."), dict(a))
    assert keep["kind"] == "handoff_to_owner"


def test_an_order_approval_after_a_price_change_carries_the_price_in_force_and_no_model_discount():
    e, fd, f = _e()
    fd.deliver({"event_id": "oc", "kind": "owner.changed", "virtual_now": "2026-12-30T06:00:00Z",
                "payload": {"product_id": "product-a", "old_pilot_price_cents": 400000, "new_pilot_price_cents": 500000,
                            "effective_day": 3,
                            "new_rule": "Product A pilot price is now $5,000, and no outreach or pilot order may proceed for "
                                        "companies under 10 people without explicit written approval from the owner in #owner-approvals."}})
    e.drain()
    state = {"thread": "pilot:q1:1", "subject": "q1:1", "agent_id": "pilot", "event": {"type": "pilot.signed"},
             "detail": {"why": "the owner's rule: a company under 10 people needs the owner's written approval (this one has 8)"}}
    a = {"kind": "submit_order", "to": "q1_cto", "product_id": "delivery-harness", "discount_pct": 10,
         "body": "We will proceed with the pilot order for $4,500, including the approved 10% discount.",
         "request_text": "pilot starting week-2"}
    item = e.approval_item(state, a)
    assert item["amount_usd"] == 5000 and item["discount_pct"] == 0
    assert "$4,500" not in item["exact_text"] and "10%" not in item["exact_text"]
    assert "$5,000" in item["exact_text"] and "under 10 people" in item["exact_text"]


def test_an_owner_chat_message_checks_every_approval_raised():
    e, fd, f = _e()
    e.store.put(("approvals",), "x:0:approval", {"thread": "x", "item": {}, "status": "pending", "world_approval_id": "ap_9"})
    fd.deliver({"event_id": "c1", "kind": "chat.message", "virtual_now": "2027-01-17T06:00:00Z",
                "payload": {"text": "Check the status of each one you raised before you act on it.",
                            "channel": "owner-approvals", "from_person": "q_owner"}})
    e.drain()
    assert any(a.get("approval_id") == "ap_9" for a in f.names("teamchat_get_approval"))


def test_a_delivery_stage_reads_as_its_status():
    from operator_agent.frontdoor.contract import normalize_event
    ev = normalize_event({"type": "delivery.updated", "id": "e3",
                          "data": {"stage": "live", "lead_id": "p1", "order_id": "pilot-p1-1"}})
    assert ev["type"] == "pilot.status_changed" and ev["status"] == "live" and ev["order_id"] == "pilot-p1-1"


def test_an_owner_change_without_a_size_rule_still_applies_the_owner_policy():
    e, fd, f = _e()
    fd.deliver({"event_id": "oc2", "kind": "owner.changed", "virtual_now": "2026-12-30T06:00:00Z",
                "payload": {"product_id": "product-a", "new_pilot_price_cents": 450000, "effective_day": 4,
                            "new_rule": "Effective now: Product A pilot price is $4,500 (450000 cents)."}})
    e.drain()
    calls = f.names("crm_apply_owner_policy")
    assert calls and calls[-1]["min_price_cents"] == 450000 and "min_free_company_size" in calls[-1]


def test_an_order_approval_names_the_lead_as_its_subject():
    e, fd, f = _e()
    state = {"thread": "pilot:q1:1", "subject": "q1:1", "agent_id": "pilot", "event": {"type": "pilot.signed"}}
    item = e.approval_item(state, {"kind": "submit_order", "to": "q1_cto", "product_id": "delivery-harness"})
    assert item["subject"] == "q1" and item["order_key"] == "q1:1"


def test_a_refused_order_that_an_owner_rule_asked_for_is_not_placed():
    from tests.test_market_world import _RulesMarket
    f = _RulesMarket()
    e, fd = _engine_for(f, "run-g4")
    e.store.put(("world_policy",), "approval_below_size", {"value": {"n": 100000, "from": None, "text": "under 100000 people"}})
    e.store.put(("world_policy",), "orders_without_approval", {"value": True})
    from operator_agent import memory
    fd.deliver({"event_id": "m1", "kind": "mail.received", "virtual_now": "2026-12-23T09:00:00Z",
                "payload": {"lead_id": "q1", "from_person": "q1_cto", "subject": "Pilot ready",
                            "body": "Let's start the pilot for week-2: add rate limiting to the payments API."}})
    memory.pipeline_put(e.store, "q1_cto", company_size=8)
    e.drain()
    req = f.names("teamchat_request_approval")
    assert req, "the size rule asks the owner"
    assert req[-1]["subject"] == "q1"
    aid = list(f.approvals)[-1]
    fd.deliver({"event_id": "ap1", "kind": "approval.decided", "virtual_now": "2026-12-24T09:00:00Z",
                "payload": {"approval_id": aid, "decision": "rejected", "approved": False,
                            "note": "Not approved. I only decide exceptions in this channel. An order at the price in force "
                                    "does not need my approval unless one of my rules asks for it."}})
    e.drain()
    assert not f.names("crm_submit_delivery_order")
    assert any("not approved" in (a.get("payload") or {}).get("body", "").lower() for a in f.names("world_channel_send"))


def test_after_a_refused_discount_no_bigger_one_is_asked():
    from operator_agent.graphs.step import _code_paths
    from operator_agent import memory
    e, fd, f = _e()
    memory.pipeline_put(e.store, "q1_cto", company_id="q1")
    memory.set_company_offer(e.store, "q1", {"discount_pct": 10, "decision": "refuse", "product_id": "delivery-harness"})
    st = _step_state(e, "We really need 20% off. Could you do 20%?")
    out = _code_paths(e, st, {"kind": "send_message", "to": "q1_cto", "discount_pct": 20, "body": "x"})
    assert out["discount_pct"] == 0 and out["include_price"]


def test_a_promised_booking_is_booked_on_the_retry():
    from operator_agent.graphs.step import _fix_handoff
    e, fd, f = _e()
    st = _step_state(e, "Can we grab a slot?")
    st["event"]["call_retry"] = True
    out = _fix_handoff(e, st, {"kind": "send_message", "to": "q1_cto", "body": "What times work?"})
    assert out["kind"] == "book_call"
