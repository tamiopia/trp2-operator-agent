"""Prices come from the registry only: a price the model writes into a body is taken out."""
from types import SimpleNamespace

from operator_agent.graphs import step


class _Tracer:
    def __init__(self):
        self.rows = []

    def step(self, **kw):
        self.rows.append(kw)


def _e(products=("delivery-harness",)):
    return SimpleNamespace(reg=SimpleNamespace(products={p: object() for p in products}), tracer=_Tracer(), store=None)


def _run(e, a, text="Can you confirm the pilot price?", person=None, monkeypatch=None):
    monkeypatch.setattr(step.memory, "vnow", lambda store: "2027-01-05T16:00:00Z")
    st = {"event": {"type": "mail.reply", "text": text}, "thread": "prospect:hana", "agent_id": "conversation"}
    step._price_from_registry(e, st, a, person or {})
    return a


def test_old_price_written_by_the_model_is_removed(monkeypatch):
    e = _e()
    a = _run(e, {"kind": "send_message", "body": "Thanks for asking. The pilot is still $900. Happy to talk.", "include_price": False,
                 "product_id": "delivery-harness"}, monkeypatch=monkeypatch)
    assert "$900" not in a["body"] and "Thanks for asking." in a["body"] and "Happy to talk." in a["body"]
    assert a["include_price"] is True and e.tracer.rows[-1]["node"] == "price_from_registry"


def test_price_question_always_gets_the_registry_price(monkeypatch):
    e = _e()
    a = _run(e, {"kind": "send_message", "body": "Sure, here it is.", "include_price": False, "product_id": ""}, monkeypatch=monkeypatch)
    assert a["include_price"] is True and a["product_id"] == "delivery-harness"


def test_no_price_question_no_change(monkeypatch):
    e = _e()
    a = _run(e, {"kind": "send_message", "body": "Tuesday works.", "include_price": False, "product_id": ""},
             text="Tuesday at 10?", monkeypatch=monkeypatch)
    assert a["include_price"] is False and not e.tracer.rows
