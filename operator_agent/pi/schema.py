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


# ---- repair: bring a near-miss answer into the action shape ------------------------------------
# Groq sometimes rejects an answer as "does not match the expected schema" and hands back what the
# model wrote (failed_generation). Usually it is one small slip: a missing field, a number sent as a
# string, a kind spelled "send_email". Repair fixes only slips like these and says what it fixed.
# It never invents a decision: an answer whose kind can't be read is still a failure.

KIND_SYNONYMS = {
    "send": "send_message", "reply": "send_message", "send_reply": "send_message", "email": "send_message",
    "send_email": "send_message", "message": "send_message", "send_mail": "send_message", "respond": "send_message",
    "book": "book_call", "book_meeting": "book_call", "schedule_call": "book_call", "book_a_call": "book_call",
    "opt_out": "mark_opt_out", "optout": "mark_opt_out", "unsubscribe": "mark_opt_out",
    "decline": "mark_declined", "declined": "mark_declined", "mark_decline": "mark_declined",
    "follow_up": "schedule_followup", "followup": "schedule_followup", "schedule_follow_up": "schedule_followup",
    "handoff": "handoff_to_owner", "hand_off": "handoff_to_owner", "escalate": "handoff_to_owner",
    "handoff_owner": "handoff_to_owner", "hand_off_to_owner": "handoff_to_owner",
    "pilot": "signal_pilot", "start_pilot": "signal_pilot", "order": "submit_order", "place_order": "submit_order",
    "status": "order_status", "check_order": "order_status", "check_order_status": "order_status",
    "report": "report_to_owner", "digest": "report_to_owner",
    "noop": "none", "no_op": "none", "no_action": "none", "nothing": "none", "wait": "none", "skip": "none",
}
_STR_FIELDS = ["intent", "to", "product_id", "template_id", "body", "ask", "slot", "reason_code", "followup_on",
               "request_text", "note"]


def _as_bool(v):
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return v != 0
    return str(v).strip().lower() in ("true", "yes", "1", "y")


def _as_num(v):
    if v in (None, ""):
        return 0.0
    if isinstance(v, bool):
        return float(v)
    if isinstance(v, (int, float)):
        return float(v)
    return float(str(v).strip().rstrip("%").strip() or 0)


def repair(raw) -> tuple[dict, list[str]]:
    """(action, fixes). Raises ValueError when the answer can't be read as one action."""
    fixes: list[str] = []
    if isinstance(raw, list) and len(raw) == 1 and isinstance(raw[0], dict):
        raw, _ = raw[0], fixes.append("unwrapped a one-item list")
    if not isinstance(raw, dict):
        raise ValueError("answer is not a JSON object")
    if "kind" not in raw:  # {"action": {...}} and the like
        inner = [v for v in raw.values() if isinstance(v, dict) and "kind" in v]
        if len(inner) == 1:
            raw = inner[0]
            fixes.append("unwrapped a nested action")
    kind = str(raw.get("kind", "") or "").strip().lower().replace("-", "_").replace(" ", "_")
    if kind not in ACTION_KINDS:
        mapped = KIND_SYNONYMS.get(kind)
        if mapped is None:
            raise ValueError(f"unknown action kind {raw.get('kind')!r}")
        fixes.append(f"kind {raw.get('kind')!r} read as {mapped!r}")
        kind = mapped
    out = blank(kind=kind)
    missing = [k for k in out if k != "kind" and k not in raw]
    if missing:
        fixes.append("filled missing " + ", ".join(missing))
    extra = [k for k in raw if k not in out]
    if extra:
        fixes.append("dropped extra " + ", ".join(extra))
    for k in _STR_FIELDS:
        v = raw.get(k, "")
        if v is None:
            v = ""
        if not isinstance(v, str):
            fixes.append(f"{k} turned into text")
            v = v if not isinstance(v, (dict, list)) else ""
            v = str(v)
        out[k] = v
    c = raw.get("claims", [])
    if c is None or c == "":
        c = []
    if isinstance(c, str):
        c, _ = [c], fixes.append("claims turned into a list")
    if not isinstance(c, list):
        raise ValueError("claims is not a list")
    out["claims"] = [str(x) for x in c if x not in (None, "")]
    for k, conv in (("include_price", _as_bool), ("discount_pct", _as_num)):
        v = raw.get(k, out[k])
        try:
            nv = conv(v)
        except (TypeError, ValueError) as e:
            raise ValueError(f"{k} is not readable: {v!r}") from e
        if type(v) is not type(nv) and k in raw and not (isinstance(v, (int, float)) and not isinstance(v, bool) and float(v) == nv):
            fixes.append(f"{k} {v!r} read as {nv!r}")   # 0 for 0.0 is the same number: not worth a warning
        out[k] = nv
    return out, fixes


def schema_hint() -> str:
    """The action shape in words, for JSON object mode (no schema enforcement on Groq's side)."""
    return ("Return ONLY one JSON object, no prose, with exactly these keys:\n"
            f'- "kind": one of {", ".join(ACTION_KINDS)}\n'
            '- "claims": a list of strings\n- "include_price": true or false\n- "discount_pct": a number, 0 if none\n'
            "- every other key a string, '' when it does not apply: " + ", ".join(_STR_FIELDS))
