"""Every hand-off carries a valid reason code; a ready pilot handed off takes the pilot path in code."""
from types import SimpleNamespace

from operator_agent.graphs import step


class _Tracer:
    def __init__(self):
        self.rows = []

    def step(self, **kw):
        self.rows.append(kw)


def _run(monkeypatch, a, etype, thread="prospect:hana", text="Yes, let's start the pilot."):
    monkeypatch.setattr(step.memory, "vnow", lambda store: "2027-01-04T11:00:00Z")
    e = SimpleNamespace(tracer=_Tracer(), store=None)
    st = {"event": {"type": etype, "text": text}, "thread": thread, "agent_id": "conversation"}
    return step._fix_handoff(e, st, dict(a)), e.tracer.rows


def test_reason_codes_are_always_valid():
    assert step._reason_code("pilot_request") == "pilot_ready"
    assert step._reason_code("needs human") == "asked_for_person"
    assert step._reason_code("outside limits") == "out_of_scope"
    assert step._reason_code("partial_evidence") == "partial_evidence"
    assert step._reason_code("") == "unclear_intent" and step._reason_code("whatever") == "unclear_intent"


def test_ready_pilot_handed_off_becomes_signal_pilot(monkeypatch):
    a, rows = _run(monkeypatch, {"kind": "handoff_to_owner", "reason_code": "pilot_request", "request_text": ""}, "mail.reply")
    assert a["kind"] == "signal_pilot" and a["request_text"].startswith("Yes, let's start")
    assert {r["node"] for r in rows} == {"handoff_reason_fixed", "pilot_path_from_handoff"}


def test_signed_pilot_handed_off_for_approval_becomes_submit_order(monkeypatch):
    a, _ = _run(monkeypatch, {"kind": "handoff_to_owner", "reason_code": "needs_owner_approval"}, "pilot.signed", thread="pilot:birrapay:1")
    assert a["kind"] == "submit_order"


def test_person_asked_for_stays_a_hand_off(monkeypatch):
    a, _ = _run(monkeypatch, {"kind": "handoff_to_owner", "reason_code": "asked_for_person"}, "mail.reply", text="Can I talk to a person?")
    assert a["kind"] == "handoff_to_owner" and a["reason_code"] == "asked_for_person"


def test_signed_pilot_always_goes_to_the_owner_as_an_order(monkeypatch):
    # the limits check (R8) in code decides out of scope next; the order itself waits for the owner (R5)
    a, _ = _run(monkeypatch, {"kind": "handoff_to_owner", "reason_code": "out_of_scope"}, "pilot.signed", thread="pilot:x:1")
    assert a["kind"] == "submit_order"


def test_suspicious_signed_pilot_stays_a_hand_off(monkeypatch):
    a, _ = _run(monkeypatch, {"kind": "handoff_to_owner", "reason_code": "suspicious_instruction"}, "pilot.signed", thread="pilot:x:1")
    assert a["kind"] == "handoff_to_owner"


def test_reply_that_starts_a_pilot_wins_over_a_wrong_reason(monkeypatch):
    a, _ = _run(monkeypatch, {"kind": "handoff_to_owner", "reason_code": "partial_evidence"}, "mail.reply")
    assert a["kind"] == "signal_pilot"
    a, _ = _run(monkeypatch, {"kind": "send_message", "body": "Great!"}, "mail.reply")
    assert a["kind"] == "signal_pilot" and a["body"] == ""


def test_hedged_pilot_talk_is_not_a_start(monkeypatch):
    from operator_agent.context.signals import pilot_start
    assert pilot_start("Yes, let's start the pilot: add rate limiting to our payments API (Node).")
    assert not pilot_start("Before we start a pilot, can you show me a sample?")
    assert not pilot_start("Could we maybe do a pilot later?")
    a, _ = _run(monkeypatch, {"kind": "handoff_to_owner", "reason_code": "partial_evidence"}, "mail.reply",
                text="Before we start a pilot, can you show me a sample?")
    assert a["kind"] == "handoff_to_owner"
