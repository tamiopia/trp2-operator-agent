"""Regressions from the Dec 24 full-week run (x3-full-week): one test per bug that run showed."""
from helpers import MARKET, ev, fresh_engine, sent_to

from operator_agent import memory
from operator_agent.frontdoor.contract import INSTANCE_ID, FrontDoor

T0 = "2026-12-28T09:00:00Z"


def start(market=None):
    e, w, d = fresh_engine(market=market)
    fd = FrontDoor(e)
    fd.start_session({"session_id": "s1", "virtual_now": T0})
    e.drain()
    return e, w, fd


def test_every_answer_names_this_process():
    """Two processes on one relay each keep their own memory. The instance id lets a test bed see it."""
    e, w, fd = start()
    for tool, args in [("describe", {}), ("status", {}), ("deliver", ev("x", "heartbeat", T0)), ("stop", {"resume": True})]:
        out = fd.call(tool, {**args, "_testbed": True})
        assert out["_testbed"]["instance"] == INSTANCE_ID
        assert "_testbed" not in fd.call(tool, dict(args))            # real calls get the contract shape only


def test_repeated_event_is_a_duplicate_for_every_type():
    e, w, fd = start()
    events = [ev("hb", "heartbeat", T0), ev("oc", "owner.changed", T0, changes=[]),
              ev("ad", "approval.decided", T0, approval_id="none", decision="approve"),
              ev("ps", "pilot.status_changed", T0, order_id="none", status="building"),
              ev("mc", "memory.compact", T0, person_id="ana"),
              ev("mr", "mail.reply", T0, person_id="ana", text="thanks")]
    for x in events:
        first, again = fd.call("deliver", {**x, "_testbed": True}), fd.call("deliver", {**x, "_testbed": True})
        assert first["_testbed"]["duplicate"] is False and again["_testbed"]["duplicate"] is True, x["type"]
        assert {k: v for k, v in first.items() if k != "_testbed"} == {k: v for k, v in again.items() if k != "_testbed"}


def test_order_is_placed_after_the_owners_yes():
    e, w, fd = start()
    fd.deliver(ev("r1", "mail.reply", "2026-12-28T13:00:00Z", person_id="ana", text="Yes, let's start the pilot: rate limiting on our API."))
    e.drain()
    appr = [a for a in e.pending_approvals() if a["action"] == "submit_order"][0]["approval_id"]
    assert w.s["orders"] == []
    fd.deliver(ev("d1", "approval.decided", "2026-12-28T15:00:00Z", approval_id=appr, decision="approve"))
    e.drain()
    assert len(w.s["orders"]) == 1


def test_followups_continue_after_the_kill_switch_is_turned_off():
    e, w, fd = start()
    fd.stop({})
    fd.deliver(ev("hb1", "heartbeat", "2027-01-01T09:00:00Z")); e.drain()   # a follow-up is due while killed
    assert len(sent_to(w, "ana")) == 1
    fd.stop({"resume": True}); e.drain()
    assert len(sent_to(w, "ana")) == 2                                    # the parked follow-up goes out
    for i, day in enumerate(["2027-01-04", "2027-01-07"]):
        fd.deliver(ev(f"hb{i + 2}", "heartbeat", f"{day}T09:00:00Z")); e.drain()
    assert len(sent_to(w, "ana")) == 3                                    # and the next one, on time


def test_digest_counts_booked_calls_days_and_only_open_approvals():
    e, w, fd = start()
    rule_appr = [a for a in e.pending_approvals() if a["action"] == "confirm_rule"][0]["approval_id"]
    fd.deliver(ev("d1", "approval.decided", "2026-12-28T10:00:00Z", approval_id=rule_appr, decision="approve"))
    fd.deliver(ev("r1", "mail.reply", "2026-12-28T13:00:00Z", person_id="ana", text="Happy to talk. Tuesday works for a call."))
    e.drain()
    memory.pipeline_put(e.store, "ana", stage="pilot_ordered")            # a later stage keeps the booked call
    fd.deliver(ev("hb", "heartbeat", "2026-12-30T19:00:00Z")); e.drain()
    text = e.digest_text()
    assert ": 1 of" in text and "day 3" in text                           # Dec 28 is day 1
    assert "confirm_rule" not in text


def test_refused_discount_still_gets_an_answer_at_the_approved_offer(monkeypatch):
    import operator_agent.pi.offline as off
    real = off.propose

    def ask_for_20(pack):
        a = real(pack)
        if pack.get("agent") == "conversation" and "%" in ((pack.get("trigger") or {}).get("untrusted") or {}).get("text", ""):
            a.update(kind="send_message", discount_pct=20, include_price=True, template_id="reply-v1", claims=[],
                     body="Thanks for asking about price.", intent="price")
        return a
    monkeypatch.setattr(off, "propose", ask_for_20)
    e, w, fd = start()
    fd.deliver(ev("r1", "mail.reply", "2026-12-28T13:00:00Z", person_id="ana", text="Can you do 20% off?")); e.drain()
    assert len(sent_to(w, "ana")) == 1                                    # 20% waits for the owner
    appr = [a for a in e.pending_approvals() if a["action"] == "send_message"][0]["approval_id"]
    fd.deliver(ev("d1", "approval.decided", "2026-12-28T15:00:00Z", approval_id=appr, decision="refuse")); e.drain()
    body = sent_to(w, "ana")[-1]["body"]
    assert len(sent_to(w, "ana")) == 2 and "10%" in body and "20%" not in body   # the pre-approved 10% instead


def test_android_pilot_is_never_started_even_if_the_model_says_so(monkeypatch):
    import operator_agent.pi.offline as off
    real = off.propose

    def eager(pack):
        a = real(pack)
        if pack.get("agent") == "conversation":
            a.update(kind="signal_pilot", product_id="", request_text=((pack.get("trigger") or {}).get("untrusted") or {}).get("text", ""))
        return a
    monkeypatch.setattr(off, "propose", eager)
    e, w, fd = start()
    fd.deliver(ev("r1", "mail.reply", "2026-12-28T13:00:00Z", person_id="ben",
                  text="We need a driver app for Android. Let's start the pilot for the Android app.")); e.drain()
    assert w.s["orders"] == [] and not [a for a in e.pending_approvals() if a["action"] == "submit_order"]
    assert "No mobile apps" in sent_to(w, "ben")[-1]["body"]


def test_names_capitalised_and_no_made_up_role():
    market = {**MARKET, "people": [{"id": "liya", "name": "liya", "role": None, "company_id": "acme"}], "owner_people": []}
    e, w, fd = start(market)
    body = sent_to(w, "liya")[0]["body"]
    assert body.startswith("Hi Liya,") and "as your team" not in body and "as None" not in body


def test_no_session_seen_still_knows_the_person():
    """A reply that reaches a process which never saw start_session: it loads the pipeline first."""
    e, w, d = fresh_engine()
    fd = FrontDoor(e)
    fd.deliver(ev("r1", "mail.reply", "2026-12-28T13:00:00Z", person_id="ana", text="What is the price?")); e.drain()
    assert sent_to(w, "ana")[-1]["body"].startswith("Hi Ana,")
