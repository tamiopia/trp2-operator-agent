"""The Pi provider layer against a fake Groq server (the real groq SDK code path, no key, no network)."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

REAL_GROQ = True   # the real groq SDK against the fake HTTP server below (no fake brain)

ACTION = {"kind": "send_message", "intent": "price", "to": "", "product_id": "delivery-harness", "template_id": "reply-v1",
          "body": "Here is the price.", "ask": "", "claims": [], "include_price": True, "discount_pct": 0, "slot": "",
          "reason_code": "", "followup_on": "", "request_text": "", "note": "fake"}


class Fake(BaseHTTPRequestHandler):
    calls: list = []
    fail_first = 0            # 429s before success
    reject_model = None       # this model answers 400
    reject_schema = False     # 400 on response_format json_schema
    schema_miss: list = []    # failed_generation texts: answer json_schema calls with Groq's schema 400

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["content-length"])) or b"{}")
        Fake.calls.append((self.path, body))
        if not self.path.endswith("/chat/completions"):
            return self._send(404, {})
        if Fake.fail_first > 0:
            Fake.fail_first -= 1
            return self._send(429, {"error": {"message": "rate limit", "type": "rate_limit_exceeded"}})
        if body["model"] == Fake.reject_model:
            return self._send(400, {"error": {"message": "model decommissioned", "type": "invalid_request_error"}})
        if Fake.schema_miss and body.get("response_format", {}).get("type") == "json_schema":
            return self._send(400, _schema_miss(Fake.schema_miss.pop(0)))
        if Fake.reject_schema and body.get("response_format", {}).get("type") == "json_schema":
            return self._send(400, {"error": {"message": "response_format json_schema is not supported for this model", "type": "invalid_request_error"}})
        return self._send(200, {"id": "c1", "object": "chat.completion", "created": 0, "model": body["model"],
                                "choices": [{"index": 0, "finish_reason": "stop",
                                             "message": {"role": "assistant", "content": json.dumps({**ACTION, "note": body["model"]})}}],
                                "usage": {"prompt_tokens": 1000, "completion_tokens": 100, "total_tokens": 1100}})

    def _send(self, code, obj):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture()
def fake(monkeypatch, tmp_path):
    srv = HTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setenv("GROQ_BASE_URL", f"http://127.0.0.1:{srv.server_port}")
    Fake.calls, Fake.fail_first, Fake.reject_model, Fake.reject_schema, Fake.schema_miss = [], 0, None, False, []
    yield tmp_path
    srv.shutdown()


def _agent(primary, fallback, effort="low"):
    from operator_agent.registry.models import AgentRecord
    return AgentRecord(id="conversation", version=1, model={"primary": primary, "fallback": fallback, "effort": effort,
                                                             "max_cost_usd_per_day": 1.0})


def test_strict_structured_output_and_retry_on_429(fake):
    from operator_agent.pi import Pi
    Fake.fail_first = 2
    pi = Pi(str(fake / "p.db"), sleep=lambda s: None)
    r = pi.propose(_agent("groq:openai/gpt-oss-120b", ["groq:openai/gpt-oss-20b"]), "sys", {"x": 1}, vday="2026-12-28")
    assert r.spec == "groq:openai/gpt-oss-120b" and r.action["kind"] == "send_message"
    assert [a.get("retryable") is not None for a in r.attempts] == [True, True, False]
    req = Fake.calls[-1][1]
    rf = req["response_format"]
    assert rf["type"] == "json_schema" and rf["json_schema"]["strict"] is True
    assert rf["json_schema"]["schema"]["additionalProperties"] is False
    assert set(rf["json_schema"]["schema"]["required"]) == set(rf["json_schema"]["schema"]["properties"])
    assert req["reasoning_effort"] == "low" and req["max_completion_tokens"] >= 2048
    assert r.cost_usd == pytest.approx(1000 / 1e6 * 0.33 + 100 / 1e6 * 0.71)
    assert pi.spent("conversation", "2026-12-28") > 0


def test_20b_with_strict_schema(fake):
    from operator_agent.pi import Pi
    pi = Pi(str(fake / "p.db"), sleep=lambda s: None)
    r = pi.propose(_agent("groq:openai/gpt-oss-20b", ["groq:openai/gpt-oss-120b"]), "sys", {"x": 1}, vday="d")
    assert r.spec == "groq:openai/gpt-oss-20b" and r.action["note"] == "openai/gpt-oss-20b"
    assert Fake.calls[-1][1]["response_format"]["json_schema"]["strict"] is True


def test_fallback_to_the_other_groq_model(fake):
    from operator_agent.pi import Pi
    Fake.reject_model = "openai/gpt-oss-120b"
    pi = Pi(str(fake / "p.db"), sleep=lambda s: None)
    r = pi.propose(_agent("groq:openai/gpt-oss-120b", ["groq:openai/gpt-oss-20b"]), "sys", {"x": 1}, vday="d")
    assert r.spec == "groq:openai/gpt-oss-20b" and r.action["note"] == "openai/gpt-oss-20b"


def test_json_object_mode_when_json_schema_is_rejected(fake):
    from operator_agent.pi import Pi
    Fake.reject_schema = True
    pi = Pi(str(fake / "p.db"), sleep=lambda s: None)
    r = pi.propose(_agent("groq:openai/gpt-oss-120b", []), "sys", {"x": 1}, vday="d")
    assert r.spec == "groq:openai/gpt-oss-120b"
    assert Fake.calls[-1][1]["response_format"] == {"type": "json_object"}


def test_no_key_means_no_model_and_no_offline_brain(monkeypatch, tmp_path):
    from operator_agent.pi import Pi
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    pi = Pi(str(tmp_path / "p.db"))
    assert pi.chain("groq:openai/gpt-oss-120b", ["groq:openai/gpt-oss-20b"]) == [] and not pi.ready()
    r = pi.propose(_agent("groq:openai/gpt-oss-120b", ["groq:openai/gpt-oss-20b"]), "sys", {"x": 1}, vday="d")
    assert r.action is None and "GROQ_API_KEY" in r.error


def test_both_models_failing_gives_no_action(fake):
    from operator_agent.pi import Pi
    Fake.fail_first = 99
    pi = Pi(str(fake / "p.db"), sleep=lambda s: None)
    r = pi.propose(_agent("groq:openai/gpt-oss-120b", ["groq:openai/gpt-oss-20b"]), "sys", {"x": 1}, vday="d")
    assert r.action is None and "429" in r.error or "rate" in r.error.lower()
    assert {a["spec"] for a in r.attempts} == {"groq:openai/gpt-oss-120b", "groq:openai/gpt-oss-20b"}


def test_cost_guard_skips_live_calls(fake):
    from operator_agent.pi import Pi
    pi = Pi(str(fake / "p.db"), sleep=lambda s: None)
    pi._log("d", "conversation", "groq:openai/gpt-oss-120b", True, 0, 0, 5.0, "")
    r = pi.propose(_agent("groq:openai/gpt-oss-120b", ["groq:openai/gpt-oss-20b"]), "sys", {"x": 1}, vday="d")
    assert r.over_budget and r.action is None and not Fake.calls


# ---- Groq's schema check (400 json_validate_failed with failed_generation) -------------------------

def _schema_miss(gen):
    return {"error": {"message": "Generated JSON does not match the expected schema. Please adjust your prompt. "
                                 "See 'failed_generation' for more details.", "type": "invalid_request_error",
                      "code": "json_validate_failed", "failed_generation": gen}}


def test_schema_miss_is_repaired_from_failed_generation(fake, monkeypatch):
    from operator_agent.pi import Pi
    gen = json.dumps({"kind": "send_email", "body": "Thanks, here is the price.", "include_price": "true",
                      "discount_pct": "0", "claims": "ev-1", "extra": 1})
    monkeypatch.setattr(Fake, "schema_miss", [gen])
    pi = Pi(str(fake / "p.db"), sleep=lambda s: None)
    r = pi.propose(_agent("groq:openai/gpt-oss-20b", ["groq:openai/gpt-oss-120b"]), "sys", {"x": 1}, vday="d")
    assert r.spec == "groq:openai/gpt-oss-20b" and len(Fake.calls) == 1      # no second call, no fallback
    a = r.action
    assert a["kind"] == "send_message" and a["include_price"] is True and a["claims"] == ["ev-1"] and a["discount_pct"] == 0
    note = r.attempts[-1]["answer"]
    assert note["via"] == "failed_generation" and any("send_email" in f for f in note["fixes"])


def test_unreadable_schema_miss_retries_once_in_json_object_mode(fake, monkeypatch):
    from operator_agent.pi import Pi
    monkeypatch.setattr(Fake, "schema_miss", ['{"kind": "dance", "body": "x"}'])
    pi = Pi(str(fake / "p.db"), sleep=lambda s: None)
    r = pi.propose(_agent("groq:openai/gpt-oss-20b", ["groq:openai/gpt-oss-120b"]), "sys", {"x": 1}, vday="d")
    assert r.spec == "groq:openai/gpt-oss-20b" and r.action["kind"] == "send_message"
    assert [c[1]["response_format"]["type"] for c in Fake.calls] == ["json_schema", "json_object"]
    assert "Return ONLY one JSON object" in Fake.calls[-1][1]["messages"][0]["content"]
    assert r.attempts[-1]["answer"]["via"] == "json_object"


def test_two_schema_misses_move_the_model_to_json_object_mode(fake, monkeypatch):
    from operator_agent.pi import Pi
    monkeypatch.setattr(Fake, "schema_miss", ['{"kind": "send_message"}', '{"kind": "send_message"}'])
    pi = Pi(str(fake / "p.db"), sleep=lambda s: None)
    ag = _agent("groq:openai/gpt-oss-20b", [])
    for _ in range(3):
        r = pi.propose(ag, "sys", {"x": 1}, vday="d")
        assert r.action["kind"] == "send_message"
    assert [c[1]["response_format"]["type"] for c in Fake.calls] == ["json_schema", "json_schema", "json_object"]


def test_repair_refuses_to_guess_a_decision():
    from operator_agent.pi.schema import repair
    import pytest as _p
    with _p.raises(ValueError):
        repair({"kind": "transfer_money"})
    with _p.raises(ValueError):
        repair("not an object")
    a, fixes = repair({"action": {"kind": "handoff", "reason_code": "asked_for_person"}})
    assert a["kind"] == "handoff_to_owner" and a["reason_code"] == "asked_for_person" and fixes
