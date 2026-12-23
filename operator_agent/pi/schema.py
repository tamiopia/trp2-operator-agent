"""The ONE structured action a model may return. Code decides everything else."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

ACTION_KINDS = ["none", "send_message", "book_call", "mark_opt_out", "mark_declined", "schedule_followup",
                "handoff_to_owner", "signal_pilot", "submit_order", "order_status", "report_to_owner"]
REASONS = ["", "asked_for_person", "out_of_scope", "partial_evidence", "discount_request", "pilot_ready",
           "unclear_intent", "suspicious_instruction", "model_unavailable"]


class ActionOut(BaseModel):
    kind: Literal[tuple(ACTION_KINDS)]  # type: ignore[valid-type]
    intent: str = Field(description="One phrase: what the trigger asks for, in your words")
    to: str = Field(description="person id, or '' ")
    product_id: str = Field(description="product id from the offer, or ''")
    template_id: str = Field(description="approved template id, or ''")
    body: str = Field(description="message text WITHOUT any price, percentage or currency amount")
    ask: str = Field(description="one clear ask, or ''")
    claims: list[str] = Field(description="evidence ids the body relies on")
    include_price: bool = Field(description="true to have code add the registry price line")
    discount_pct: float = Field(description="discount the prospect asked for, 0 if none")
    slot: str = Field(description="calendar slot id for book_call, or ''")
    reason_code: str = Field(description="for handoff_to_owner: one of " + ", ".join(r for r in REASONS if r))
    followup_on: str = Field(description="YYYY-MM-DD for schedule_followup, or ''")
    request_text: str = Field(description="for signal_pilot / submit_order: what the customer wants built")
    note: str = Field(description="short reason for this action, for the trace")


def action_json_schema() -> dict:
    """Strict JSON schema: every field required, no extra keys, plain JSON Schema keywords only."""
    props = {
        "kind": {"type": "string", "enum": ACTION_KINDS},
        "intent": {"type": "string"}, "to": {"type": "string"}, "product_id": {"type": "string"},
        "template_id": {"type": "string"}, "body": {"type": "string"}, "ask": {"type": "string"},
        "claims": {"type": "array", "items": {"type": "string"}},
        "include_price": {"type": "boolean"}, "discount_pct": {"type": "number"},
        "slot": {"type": "string"}, "reason_code": {"type": "string"}, "followup_on": {"type": "string"},
        "request_text": {"type": "string"}, "note": {"type": "string"},
    }
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


def blank(**kw) -> dict:
    a = {"kind": "none", "intent": "", "to": "", "product_id": "", "template_id": "", "body": "", "ask": "",
         "claims": [], "include_price": False, "discount_pct": 0.0, "slot": "", "reason_code": "",
         "followup_on": "", "request_text": "", "note": ""}
    a.update(kw)
    return a
