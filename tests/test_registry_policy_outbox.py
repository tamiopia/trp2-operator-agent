import json

from helpers import fresh_engine

from operator_agent.executor.outbox import Outbox, run_once
from operator_agent.executor.policy import decide_tier
from operator_agent.pi.schema import blank
from operator_agent.registry.lint import lint


def test_registries_load_and_lint_clean():
    e, _, _ = fresh_engine()
    assert set(e.reg.agents) == {"lead", "research", "outreach", "conversation", "pilot"}
    assert len(e.reg.owner.rules) >= 10
    assert lint(e.reg) == []
    for a in ("lead", "conversation", "research"):                     # strong agents: Groq 120B
        assert e.reg.agents[a].model.primary == "groq:openai/gpt-oss-120b"
    for a in ("outreach", "pilot"):                                    # small agents: Groq 20B
        assert e.reg.agents[a].model.primary == "groq:openai/gpt-oss-20b"
    assert all(s.startswith(("groq:", "offline:")) for a in e.reg.agents.values() for s in [a.model.primary, *a.model.fallback])


def test_owner_change_is_a_new_version():
    e, _, _ = fresh_engine()
    before = e.reg.version_stamp()
    e.reg.apply_owner_change("product:delivery-harness", "offer.pilot.price_usd", 1100)
    assert e.reg.products["delivery-harness"].pilot_price() == 1100
    assert e.reg.version_stamp() != before and "delivery-harness:2" in e.reg.version_stamp()


def test_bad_product_entry_is_skipped(tmp_path):
    import shutil
    from operator_agent.registry import Registry
    root = tmp_path / "reg"
    shutil.copytree("registries", root)
    (root / "products" / "broken.yaml").write_text("id: broken\nversion: 1\nstatus: live\n")
    reg = Registry(root)
    assert "broken" not in reg.products and any("broken" in x for x in reg.errors)


def _send(**kw):
    base = dict(kind="send_message", to="ana", product_id="delivery-harness", template_id="reply-v1",
                body="Hi Ana", claims=["ev-release-flow"])
    return blank(**{**base, **kw})


def test_policy_tiers():
    e, _, _ = fresh_engine()
    conv = e.reg.agents["conversation"]
    s = e.store
    assert decide_tier(_send(), conv, e.reg, s)[0] == "tell"
    assert decide_tier(_send(claims=["ev-made-up"]), conv, e.reg, s)[:2] == ("never", "R4")
    assert decide_tier(_send(discount_pct=25.0), conv, e.reg, s)[:2] == ("wait", "R2")
    assert decide_tier(_send(discount_pct=10.0), conv, e.reg, s)[0] == "tell"          # pre-approved
    assert decide_tier({**_send(), "body": "only $1 today"}, conv, e.reg, s)[:2] == ("wait", "R2")
    assert decide_tier({**_send(), "template_id": "brand-new"}, conv, e.reg, s)[:2] == ("wait", "R6")
    out = e.reg.agents["outreach"]
    assert decide_tier(blank(kind="submit_order", to="ana"), out, e.reg, s)[:2] == ("never", "tool-not-in-agent-record")
    from operator_agent import memory
    memory.opt_out(s, "ana", "test")
    assert decide_tier(_send(), conv, e.reg, s)[:2] == ("never", "R1")
    assert decide_tier(_send(), conv, e.reg, s, approved=True)[:2] == ("never", "R1")  # no approval unlocks never
    pilot = e.reg.agents["pilot"]
    order = blank(kind="submit_order", to="ben", product_id="delivery-harness", request_text="build our iOS app")
    assert decide_tier(order, pilot, e.reg, s)[:2] == ("never", "R8")
    order2 = blank(kind="submit_order", to="ben", product_id="delivery-harness", request_text="add caching to the orders API")
    assert decide_tier(order2, pilot, e.reg, s)[:2] == ("wait", "R5")


def test_run_once_is_exactly_once(tmp_path):
    ob = Outbox(str(tmp_path / "o.db"))
    sent = []

    def do(k):
        sent.append(k)
        return {"id": len(sent)}
    assert run_once(ob, "k1", "send", {}, do, lambda k: None) == {"id": 1}
    assert run_once(ob, "k1", "send", {}, do, lambda k: None) == {"id": 1}
    assert sent == ["k1"]
    ob.reserve("k2", "send", {})                      # crashed after the action, before done
    assert run_once(ob, "k2", "send", {}, do, lambda k: {"id": "found"}) == {"id": "found"}
    assert sent == ["k1"]
    assert json.dumps(ob.rows())
