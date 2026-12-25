from operator_agent.graphs import step


class _E:
    def __init__(self):
        self.seen = []


def test_decline_has_no_pitch(monkeypatch):
    monkeypatch.setattr(step, "_tr", lambda *a, **k: None)
    a = {"kind": "send_message", "reason_code": "out_of_scope", "ask": "Want a call?",
         "body": "Thanks for asking, but we can't run fully air-gapped. Our pilot is $900 and starts Monday. "
                 "Happy to talk about a demo instead. Sorry we can't help there."}
    assert step.is_decline(a)
    step._plain_decline(_E(), {}, a)
    assert "pilot" not in a["body"] and "demo" not in a["body"] and "$" not in a["body"]
    assert a["body"].startswith("Thanks for asking") and "Sorry we can't help there." in a["body"]
    assert a["ask"] == "" and not a["include_price"]


def test_normal_reply_is_not_a_decline():
    assert not step.is_decline({"kind": "send_message", "reason_code": "", "intent": "answer the price question"})
    assert step.is_decline({"kind": "send_message", "intent": "decline the unsupported air-gap ask"})
