"""The Pi provider layer against fake Anthropic and Groq servers (real SDK code paths, no keys, no network)."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

ACTION = {"kind": "send_message", "intent": "price", "to": "", "product_id": "delivery-harness", "template_id": "reply-v1",
          "body": "Here is the price.", "ask": "", "claims": [], "include_price": True, "discount_pct": 0, "slot": "",
          "reason_code": "", "followup_on": "", "request_text": "", "note": "fake"}


class Fake(BaseHTTPRequestHandler):
    calls: list = []
    fail_first_anthropic = 0
    anthropic_status = 200

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["content-length"])) or b"{}")
        Fake.calls.append((self.path, body))
        if self.path.startswith("/v1/messages"):
            if Fake.fail_first_anthropic > 0:
                Fake.fail_first_anthropic -= 1
                return self._send(429, {"type": "error", "error": {"type": "rate_limit_error", "message": "slow down"}})
            if Fake.anthropic_status != 200:
                return self._send(Fake.anthropic_status, {"type": "error", "error": {"type": "invalid_request_error", "message": "bad"}})
            return self._send(200, {"id": "msg_1", "type": "message", "role": "assistant", "model": body["model"],
                                    "content": [{"type": "text", "text": json.dumps(ACTION)}], "stop_reason": "end_turn",
                                    "stop_sequence": None, "usage": {"input_tokens": 1000, "output_tokens": 100}})
        if self.path.endswith("/chat/completions"):
            return self._send(200, {"id": "c1", "object": "chat.completion", "created": 0, "model": body["model"],
                                    "choices": [{"index": 0, "finish_reason": "stop",
                                                 "message": {"role": "assistant", "content": json.dumps({**ACTION, "note": "groq"})}}],
                                    "usage": {"prompt_tokens": 500, "completion_tokens": 50, "total_tokens": 550}})
        self._send(404, {})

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
    url = f"http://127.0.0.1:{srv.server_port}"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", url)
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.setenv("GROQ_BASE_URL", url)
    Fake.calls, Fake.fail_first_anthropic, Fake.anthropic_status = [], 0, 200
    yield tmp_path
    srv.shutdown()


def _agent(primary, fallback):
    from operator_agent.registry.models import AgentRecord
    return AgentRecord(id="conversation", version=1, model={"primary": primary, "fallback": fallback, "max_cost_usd_per_day": 1.0})


def test_claude_call_with_retry_on_429(fake):
    from operator_agent.pi import Pi
    Fake.fail_first_anthropic = 2
    pi = Pi(str(fake / "p.db"), mode="auto", sleep=lambda s: None)
    r = pi.propose(_agent("anthropic:claude-opus-5-6", ["groq:openai/gpt-oss-120b"]), "sys", {"x": 1}, vday="2026-12-28")
    assert r.spec == "anthropic:claude-opus-5-6" and r.action["kind"] == "send_message"
    assert [a.get("retryable") is not None for a in r.attempts] == [True, True, False]
    assert r.cost_usd == pytest.approx(1000 / 1e6 * 4 + 100 / 1e6 * 20)
    req = [b for p, b in Fake.calls if p.startswith("/v1/messages")][-1]
    assert req["output_config"]["format"]["type"] == "json_schema" and req["fallbacks"] == "default"
    assert pi.spent("conversation", "2026-12-28") > 0


def test_fallback_to_groq_when_claude_rejects(fake):
    from operator_agent.pi import Pi
    Fake.anthropic_status = 400
    pi = Pi(str(fake / "p.db"), mode="auto", sleep=lambda s: None)
    r = pi.propose(_agent("anthropic:claude-opus-5-6", ["groq:openai/gpt-oss-120b"]), "sys", {"x": 1}, vday="d")
    assert r.spec == "groq:openai/gpt-oss-120b" and r.action["note"] == "groq"


def test_no_keys_means_offline(monkeypatch, tmp_path):
    from operator_agent.pi import Pi
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    pi = Pi(str(tmp_path / "p.db"), mode="auto")
    assert pi.chain("anthropic:claude-opus-5-6", ["groq:openai/gpt-oss-120b"]) == ["offline:rules"]


def test_cost_guard_skips_live_calls(fake):
    from operator_agent.pi import Pi
    pi = Pi(str(fake / "p.db"), mode="auto", sleep=lambda s: None)
    pi._log("d", "conversation", "anthropic:claude-opus-5-6", True, 0, 0, 5.0, "")
    r = pi.propose(_agent("anthropic:claude-opus-5-6", ["offline:rules"]), "sys",
                   {"agent": "conversation", "trigger": {"type": "mail.reply", "untrusted": {"text": "price?"}}, "offer": []}, vday="d")
    assert r.over_budget and r.spec == "offline:rules"
