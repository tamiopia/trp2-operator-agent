"""Groq only: no offline brain at runtime. A step whose models both fail is held and retried on the
next tick (nothing is sent from rules), a move from 120B to 20B is logged with its reason, and a
discount nobody asked for is removed by code."""
import json

import fake_brain
from helpers import ev, fresh_engine, sent_to

from operator_agent.frontdoor.contract import FrontDoor
from operator_agent.pi import runtime
from operator_agent.pi.providers import Fatal, Retryable

T0 = "2026-12-28T09:00:00Z"


def start():
    e, w, d = fresh_engine()
    fd = FrontDoor(e)
    fd.start_session({"session_id": "s1", "virtual_now": T0})
    e.drain()
    return e, w, fd


def trace(e, node):
    return [json.loads(l) for l in (e.data / "traces" / "steps.jsonl").read_text().splitlines() if f'"node": "{node}"' in l]


class Flaky(fake_brain.FakeBrainProvider):
    """Fails every call while DOWN is set (a 429 from Groq), then answers like the fake brain."""
    DOWN = False
    FAIL_MODEL = None

    def complete(self, model, *a, **kw):
        if Flaky.DOWN:
            raise Retryable("groq: 429 rate_limit_exceeded")
        if model == Flaky.FAIL_MODEL:
            raise Fatal("groq: 400 model decommissioned")
        return super().complete(model, *a, **kw)


def test_no_offline_brain_at_runtime():
    assert set(runtime.PROVIDERS) == {"groq"} or runtime.PROVIDERS["groq"] is fake_brain.FakeBrainProvider
    import importlib.util
    assert importlib.util.find_spec("operator_agent.pi.offline") is None


def test_both_models_down_holds_the_step_and_retries_on_the_next_tick(monkeypatch):
    monkeypatch.setattr(runtime, "PROVIDERS", {"groq": Flaky})
    monkeypatch.setenv("PI_MAX_ATTEMPTS", "1")
    e, w, fd = start()
    e.pi.sleep = lambda s: None
    before = len(sent_to(w, "ana"))
    Flaky.DOWN = True
    try:
        fd.deliver(ev("r1", "mail.reply", "2026-12-28T13:00:00Z", person_id="ana", text="What is the price?")); e.drain()
        assert len(sent_to(w, "ana")) == before                           # nothing sent from rules
        assert e.queue.held() == 1 and e.status()["held_for_model"] == 1
        assert "429" in e.status()["last_model_error"]["why"]
        assert "Waiting on Groq: 1 step(s)" in e.digest_text()
        assert trace(e, "held_for_model") and trace(e, "model_unavailable")
    finally:
        Flaky.DOWN = False
    fd.deliver(ev("hb1", "heartbeat", "2026-12-28T15:00:00Z")); e.drain()  # the next tick
    assert len(sent_to(w, "ana")) == before + 1 and "$900" in sent_to(w, "ana")[-1]["body"]
    assert e.queue.held() == 0


def test_move_from_120b_to_20b_is_logged_with_its_reason(monkeypatch):
    monkeypatch.setattr(runtime, "PROVIDERS", {"groq": Flaky})
    Flaky.FAIL_MODEL = "openai/gpt-oss-120b"
    try:
        e, w, fd = start()
        fd.deliver(ev("r1", "mail.reply", "2026-12-28T13:00:00Z", person_id="ana", text="What is the price?")); e.drain()
    finally:
        Flaky.FAIL_MODEL = None
    fb = trace(e, "model_fallback")
    assert fb and fb[0]["from_model"] == "groq:openai/gpt-oss-120b" and fb[0]["to_model"] == "groq:openai/gpt-oss-20b"
    assert "400" in fb[0]["why"][0]
    assert "$900" in sent_to(w, "ana")[-1]["body"]


def test_unasked_discount_is_removed(monkeypatch):
    real = fake_brain.propose

    def generous(pack):
        a = real(pack)
        if a.get("kind") in ("send_message", "submit_order"):
            a.update(discount_pct=10, include_price=True)
        return a
    monkeypatch.setattr(fake_brain, "propose", generous)
    e, w, fd = start()
    assert "10%" not in sent_to(w, "ana")[0]["body"]                     # first mail: nobody asked
    fd.deliver(ev("r1", "mail.reply", "2026-12-28T13:00:00Z", person_id="ana", text="Let's start the pilot: rate limiting on our API.")); e.drain()
    appr = [a for a in e.pending_approvals() if a["action"] == "submit_order"][0]["approval_id"]
    item = e.store.get(("approvals",), appr).value["item"]
    assert item["discount_pct"] == 0                                    # the pilot order: no discount either
    fd.deliver(ev("r2", "mail.reply", "2026-12-28T14:00:00Z", person_id="ben", text="Could you do a discount on the price?")); e.drain()
    assert "10%" in sent_to(w, "ben")[-1]["body"]                       # asked: the pre-approved 10% stays


def test_agent_will_not_start_without_a_groq_key(monkeypatch):
    from operator_agent.frontdoor import relay_worker
    from operator_agent.pi.providers import GroqProvider
    monkeypatch.setattr(runtime, "PROVIDERS", {"groq": GroqProvider})
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setenv("SIMHOURS_RELAY_MCP_URL", "http://127.0.0.1:9/relay/mcp")
    monkeypatch.setenv("SIMHOURS_RELAY_KEY", "k")
    assert relay_worker.main() == 2


def test_cost_report_and_pnl_from_real_records():
    e, w, fd = start()
    fd.deliver(ev("r1", "mail.reply", "2026-12-28T13:00:00Z", person_id="ana", text="Let's start the pilot: rate limiting on our API.")); e.drain()
    appr = [a for a in e.pending_approvals() if a["action"] == "submit_order"][0]["approval_id"]
    fd.deliver(ev("d1", "approval.decided", "2026-12-28T15:00:00Z", approval_id=appr, decision="approve")); e.drain()
    c = e.cost_report()
    assert c["total"]["calls"] == len(c["calls"]) > 0 and set(c["by_agent"]) >= {"outreach", "conversation", "pilot"}
    p = e.pnl()
    assert p["revenue_usd"] == 900.0 and p["model_cost_usd"] == c["total"]["cost_usd"]
    assert p["delivery_cost_usd"] is None and p["net_before_delivery_usd"] == round(900.0 - c["total"]["cost_usd"], 2)
    assert trace(e, "order_revenue")[0]["price_usd"] == 900.0
