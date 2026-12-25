import os
"""Operator contract v1 (operator@1.0.0): exact answer shapes, repeats, stop, the new event kinds,
the world block, and world tools found through tools/list."""
import json

from helpers import MARKET, ev, fresh_engine, sent_to

from operator_agent import memory
from operator_agent.frontdoor.contract import FrontDoor
from operator_agent.world.mcp import map_world_tools, world_from_env_or_session

T0 = "2027-01-04T08:00:00Z"
MKT = {**MARKET, "people": [{**p, "email": f"{p['id']}@example.test"} for p in MARKET["people"]]}
START = {"run_id": "run-1", "client_name": "Tamagn", "brief": "Book qualified calls.",
         "goal": {"text": "Qualified calls booked", "measure": "calls_booked"},
         "world": {"mcp_url": "https://world.example.test/mcp", "operator_token": "op_secret_123", "expires_at": "2099-01-01T00:00:00Z"},
         "virtual_now": T0}


def start():
    e, w, d = fresh_engine(market=MKT)
    fd = FrontDoor(e)
    e._world = w  # the sandbox world stands in for world.mcp_url
    first = fd.call("start_session", dict(START))
    e._world = w
    e.drain()
    return e, w, fd, first


def contract(kind, event_id, payload, t=T0):
    return {"event_id": event_id, "kind": kind, "virtual_now": t, "payload": payload}


def test_describe_and_start_session_shapes_and_repeat():
    e, w, fd, first = start()
    d = fd.call("describe", {})
    assert d["contract"] == "operator" and d["contract_version"] == "1"
    assert first == {"accepted": True, "message": first["message"]} and isinstance(first["message"], str)
    again = fd.call("start_session", dict(START))
    assert again == first and len([m for m in w.s["sent"]]) == len(sent_to(w, "ana")) + len(sent_to(w, "ben"))  # nothing new


def test_world_token_kept_out_of_records_and_traces_but_survives_a_restart():
    e, w, fd, _ = start()
    assert "op_secret_123" not in (e.control.get("session") or "")
    assert "op_secret_123" not in (e.data / "traces" / "steps.jsonl").read_text()
    saved = json.loads((e.data / ".world_token.json").read_text())
    assert saved["operator_token"] == "op_secret_123" and saved["expires_at"] == "2099-01-01T00:00:00Z"
    world = world_from_env_or_session(e.session(), data=e.data)   # a restarted process finds the token
    assert world.c.token == "op_secret_123"


def test_relay_key_never_opens_a_real_world(monkeypatch, tmp_path):
    monkeypatch.setenv("SIMHOURS_RELAY_KEY", "sk_relay")
    monkeypatch.delenv("SIMHOURS_WORLD_TOKEN", raising=False)
    real = world_from_env_or_session({"world": {"mcp_url": "https://world.example.test/mcp"}}, data=tmp_path)
    local = world_from_env_or_session({"world": {"mcp_url": "http://127.0.0.1:7410/solve/mcp"}}, data=tmp_path)
    assert real.c.token is None and local.c.token == "sk_relay"


def test_deliver_answers_for_every_week3_kind_and_repeats():
    e, w, fd, _ = start()
    events = [contract("tick", "t1", {}), contract("mail.received", "m1", {"from": "ana@example.test", "subject": "Re: hi", "body": "What is the price?"}),
              contract("approval.decided", "a1", {"approval_id": "none", "decision": "approve"}),
              contract("owner.changed", "o1", {"changes": []}),
              contract("call.updated", "c1", {"booking_id": "b-x", "person_id": "ben", "status": "cancelled"}),
              contract("delivery.updated", "d1", {"order_id": "none", "status": "building"})]
    for x in events:
        a = fd.call("deliver", dict(x))
        assert set(a) <= {"event_id", "status", "ack", "summary", "usage"} and a["event_id"] == x["event_id"]
        assert a["status"] in ("handled", "deferred", "ignored", "accepted") and len(a.get("summary", "")) <= 2000
        assert fd.call("deliver", dict(x)) == a                        # a repeat: the first answer
    assert fd.call("deliver", contract("weather.changed", "w1", {}))["status"] == "ignored"
    e.drain()
    assert "$900" in sent_to(w, "ana")[-1]["body"]                     # mail.received matched by the sender's address
    assert memory.pipeline_get(e.store, "ben").get("call_status") == "cancelled"
    raws = [json.loads(l) for l in (e.data / "traces" / "steps.jsonl").read_text().splitlines() if '"raw_event"' in l]
    assert {r["kind"] for r in raws} >= {"tick", "mail.received", "call.updated", "delivery.updated"}


def test_status_states():
    e, w, fd, _ = start()
    assert fd.call("status", {})["state"] == "idle"
    fd.call("deliver", contract("tick", "t1", {}))
    s = fd.call("status", {})
    assert s == {"state": "working"}                 # only the required field, unless a shape is chosen
    for shape, want in (("strings", ["t1"]), ("objects", [{"event_id": "t1"}])):
        os.environ["OPERATOR_STATUS_FIELDS"] = shape
        try:
            s = fd.call("status", {})
            assert s["in_flight"] == want and isinstance(s["memory_version"], int)
        finally:
            os.environ.pop("OPERATOR_STATUS_FIELDS", None)
    e.drain()
    assert fd.call("status", {})["state"] == "idle"


def test_stop_shape_repeat_and_no_world_writes_after():
    e, w, fd, _ = start()
    before = len(w.s["sent"])
    a = fd.call("stop", {"stop_id": "s1", "reason": "owner pressed stop", "virtual_now": T0})
    assert a["stopped"] is True and isinstance(a["open_actions"], int) and a["open_actions"] >= 0
    assert fd.call("stop", {"stop_id": "s1", "reason": "again", "virtual_now": T0}) == a
    assert fd.call("status", {})["state"] == "stopped"
    d = fd.call("deliver", contract("mail.received", "m1", {"person_id": "ana", "text": "What is the price?"}))
    assert d["status"] == "deferred"
    fd.call("deliver", contract("tick", "t2", {}, t="2027-01-08T09:00:00Z"))
    e.drain()
    assert len(w.s["sent"]) == before and not w.s["orders"]           # nothing written to the world


def test_delivery_updated_moves_the_pilot_order():
    e, w, fd, _ = start()
    fd.call("deliver", contract("mail.received", "m1", {"person_id": "ana", "text": "Let's start the pilot: rate limiting on our API."})); e.drain()
    appr = [a for a in e.pending_approvals() if a["action"] == "submit_order"][0]["approval_id"]
    fd.call("deliver", contract("approval.decided", "a1", {"approval_id": appr, "decision": "approve"})); e.drain()
    oid = w.s["orders"][0]["order_id"]
    fd.call("deliver", contract("delivery.updated", "d1", {"order_id": oid, "status": "delivered"})); e.drain()
    assert "delivered" in sent_to(w, "ana")[-1]["body"]


def test_world_tools_mapped_from_tools_list():
    tools = [{"name": "send_email", "inputSchema": {"properties": {"to": {}, "body": {}}}},
             {"name": "crm_list", "inputSchema": {"properties": {}}},
             {"name": "owner_approval_request", "inputSchema": {"properties": {"item": {}}}},
             {"name": "ask_person", "inputSchema": {"properties": {"person_id": {}, "question": {}}}}]
    mapping, missing, notes = map_world_tools(tools, {})
    assert mapping["mail_send"] == "send_email" and mapping["pipeline_list"] == "crm_list"
    assert mapping["approval_request"] == "owner_approval_request" and "calendar_book" in missing
