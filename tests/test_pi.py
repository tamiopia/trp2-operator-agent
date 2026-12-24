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
    Fake.calls, Fake.fail_first, Fake.reject_model, Fake.reject_schema = [], 0, None, False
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
