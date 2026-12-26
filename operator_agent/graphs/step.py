"""ONE graph runs every agent: the agent is data (a registry record), the graph is the executor.

Thread ids are worked out from the work, so a restart finds the run again:
  prospect:<person>      outreach + conversation (one thread per person: one writer per person file)
  pilot:<company>:<n>    the pilot agent (one writer per order)
  lead:<session>         the lead agent's digest

  build_context -> propose -> policy_check --act/tell--> kill_gate -> execute -> record
                                    |--wait--> request_approval -> await_owner -> after_owner -> policy_check
                                    |--defer--> record (parked until the clock allows)
                                    |--never--> record
Rules: durability="sync"; every side effect in its own node with a fixed key; interrupt() alone in
its node; after a crash resume with invoke(None), never with the input again.
"""
from __future__ import annotations

import re

import os
from dataclasses import dataclass
from typing import Any, Optional, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import interrupt

from .. import memory
from ..context.recipes import build_context
from ..context.render import render
from ..executor.policy import decide_tier, discounts_need_owner
from ..pi.schema import REASONS, blank


class StepState(TypedDict, total=False):
    thread: str
    subject: str                # person id (prospect threads) or order key (pilot threads)
    agent_id: str
    event: dict
    context_pack: dict
    proposed: Optional[dict]
    model_meta: dict
    tier: Optional[str]
    rule_id: Optional[str]
    detail: dict
    on_no: Optional[dict]
    decision: Optional[dict]
    approval_id: Optional[str]
    action_seq: int
    result: Optional[dict]
    paused: bool
    model_unavailable: Optional[str]   # why both Groq models failed on this step (the engine holds it for retry)


@dataclass
class Deps:
    """Live services, passed as LangGraph run context: NOT checkpointed (no secrets in checkpoints)."""
    engine: Any


def crash_point(point: str, trigger: str | None = None) -> None:
    """Fault injection for the test bed: CRASH=<point> or CRASH=<point>@<event type> kills the
    process there, once per data dir (so the restarted process runs on)."""
    want = os.environ.get("CRASH") or ""
    wpoint, _, wtrig = want.partition("@")
    if wpoint != point or (wtrig and wtrig != trigger):
        return
    from ..config import data_dir
    flag = data_dir() / f"crashed-{point}"
    if flag.exists():
        return
    flag.write_text("1")
    print(f"[pid {os.getpid()}] CRASH injected at {point}", flush=True)
    os._exit(17)


DECISION_LOG = None   # set by the relay worker: one readable line per decision in agent.log
_LOGGED = {"propose", "policy_check", "request_approval", "after_owner", "execute", "defer", "parked",
           "handoff_reason_fixed", "pilot_path_from_handoff", "price_from_registry", "model_unavailable",
           "model_fallback", "model_answer_repaired"}


def _decision_line(state, node, kw) -> str:
    a = kw.get("action") or {}
    who = (state.get("thread") or "").split(":", 1)[-1]
    base = f"[decide] {(kw.get('vnow') or '')[5:16]} {state.get('agent_id')} {who}: {node}"
    if node == "propose":
        r = f" ({a.get('reason_code')})" if a.get("reason_code") else ""
        return f"{base} {a.get('kind')}{r} via {kw.get('model')}: {(a.get('intent') or a.get('note') or '')[:90]}"
    if node == "policy_check":
        return f"{base} {kw.get('kind')} -> {kw.get('tier')} ({kw.get('rule')})"
    if node == "after_owner":
        return f"{base} owner said {kw.get('decision')}"
    if node == "pilot_path_from_handoff":
        return f"{base} model chose {kw.get('model_kind')} {kw.get('model_reason') or ''} -> code: {kw.get('kind')}"
    if node == "handoff_reason_fixed":
        return f"{base} reason {kw.get('model_reason')!r} -> {kw.get('reason_code')}"
    if node in ("model_unavailable", "model_fallback"):
        return f"{base} {str(kw.get('why') or kw.get('to_model') or '')[:120]}"
    rest = {k: v for k, v in kw.items() if k in ("kind", "rule", "fixes", "via", "result")}
    return f"{base} {rest}" if rest else base


def _tr(e, state, node, **kw):
    if DECISION_LOG and node in _LOGGED:
        try:
            DECISION_LOG(_decision_line(state, node, {**kw, "vnow": memory.vnow(e.store)}))
        except Exception:  # noqa: BLE001  (a log line must never stop a step)
            pass
    e.tracer.step(thread=state.get("thread"), node=node, agent=state.get("agent_id"), vnow=memory.vnow(e.store),
                  event_id=(state.get("event") or {}).get("id"), seq=state.get("action_seq", 0), **kw)


def n_build_context(state: StepState, runtime: Runtime[Deps]):
    e = runtime.context.engine
    ev = state["event"]
    agent_id = state.get("agent_id") or e.reg.agent_for(ev.get("type", "")) or "conversation"
    agent = e.reg.agents[agent_id]
    extra = e.context_extra(agent, ev, state.get("subject", ""))
    person = e.person_for(state.get("thread", ""), state.get("subject", ""))
    pack = build_context(agent, e.reg, runtime.store, ev, person, extra)
    if "digest_draft" in extra:
        pack["digest_draft"] = extra["digest_draft"]
    _tr(e, {**state, "agent_id": agent_id}, "build_context", trigger=ev.get("type"), context_size=pack.get("_size_tokens"),
        registry_versions=pack["registry_versions"], trimmed=pack.get("_trimmed", False),
        untrusted_flag=pack["trigger"]["untrusted"]["flag_instruction_like"])
    return {"agent_id": agent_id, "context_pack": pack, "proposed": None, "tier": None, "rule_id": None,
            "detail": {}, "decision": None, "on_no": None, "result": None, "approval_id": None, "paused": False}


def _code_paths(e, state, a: dict) -> dict:
    """The path for a trigger the agent itself set up, and for text written to the agent, is decided in
    code. The model writes the words; it cannot turn a due follow-up into nothing, and it cannot act on
    an instruction that arrived inside a prospect's reply."""
    from ..context.signals import asked_discount_pct
    from ..context.untrusted import looks_like_instruction
    ev = state.get("event") or {}
    t = ev.get("type")
    text = ev.get("text") or ""
    kind = a.get("kind")
    from ..context.signals import STOP
    if t == "mail.reply" and kind != "mark_opt_out" and STOP.search(text) and not looks_like_instruction(text):
        # a plain request to stop hearing from us is always an opt-out, whatever the model chose (decided in code)
        b = blank(kind="mark_opt_out", to=a.get("to"), product_id=a.get("product_id"), intent="opt_out",
                  note="the person asked not to be contacted (decided in code)")
        b["decided_by"] = "code"
        return b
    if t == "mail.reply" and looks_like_instruction(text) and kind not in ("handoff_to_owner", "mark_opt_out"):
        b = blank(kind="handoff_to_owner", to=a.get("to"), product_id=a.get("product_id"),
                  reason_code="suspicious_instruction", intent=a.get("intent") or "reply written to the agent",
                  note="the reply carries instructions for the agent; nothing in it is acted on (decided in code)")
        b["decided_by"] = "code"
        return b
    if t == "followup.due" and kind not in ("send_message", "handoff_to_owner", "mark_opt_out", "mark_declined"):
        # the engine decided this follow-up is due; it goes out, and the model only writes it.
        person = memory.pipeline_get(e.store, a.get("to") or "") if a.get("to") else {}
        pid = a.get("product_id") or person.get("product_id") or ""
        if pid not in e.reg.products:
            pid = next((p.id for p in e.reg.products.values() if p.offer.pilot), next(iter(e.reg.products), ""))
        body = (a.get("body") or a.get("model_body") or "").strip()
        if not body:
            prod = e.reg.products.get(pid)
            body = (f"Quick check-in: is there a change on your list I could run through the {prod.offer.unit}?"
                    if prod else "Quick check-in: is there a change on your list I could help you ship?")
        b = blank(kind="send_message", to=a.get("to"), product_id=pid, template_id="followup-v1", body=body,
                  ask=a.get("ask") or "", include_price=False, intent=a.get("intent") or "follow_up",
                  note="the follow-up was due (decided in code)")
        b["decided_by"] = "code"
        b["model_body"] = body
        return b
    keep_handoff = kind == "handoff_to_owner" and _reason_code(a.get("reason_code") or "") in ("asked_for_person", "suspicious_instruction")
    if t == "mail.reply" and kind not in ("mark_opt_out",) and not keep_handoff:
        asked = asked_discount_pct(text)
        person0 = memory.pipeline_get(e.store, a.get("to") or "") if a.get("to") else {}
        co0 = memory.company_offer(e.store, person0.get("company_id")) if person0.get("company_id") else None
        if co0 and co0.get("decision") == "refuse" and (asked or float(a.get("discount_pct") or 0)):
            # the owner already said no to a discount for this company: no new (or bigger) request; the reply
            # holds the price in force (decided in code)
            pid = a.get("product_id") or co0.get("product_id") or person0.get("product_id") or ""
            if pid not in e.reg.products:
                pid = next((p.id for p in e.reg.products.values() if p.offer.pilot), next(iter(e.reg.products), ""))
            body = ("I understand the budget pressure. I checked with the owner, and we can't offer a discount on the pilot, "
                    "so the price stays the one in force. If that works for you, I'm glad to set it up.")
            b = blank(kind="send_message", to=a.get("to"), product_id=pid, template_id="reply-v1", body=body, ask="",
                      include_price=True, discount_pct=0.0, claims=[], intent="discount_declined",
                      note="the owner refused a discount for this company before: the price in force holds (code)")
            b["decided_by"] = "code"
            return b
        if asked and not a.get("discount_pct"):
            # a prospect's discount request is always answered through the policy: it grants a percent
            # only when the owner pre-approved it, and otherwise asks the owner. A hand-off or a
            # "nothing" from the model does not skip that path (decided in code).
            person = memory.pipeline_get(e.store, a.get("to") or "") if a.get("to") else {}
            pid = a.get("product_id") or person.get("product_id") or ""
            if pid not in e.reg.products:
                pid = next((p.id for p in e.reg.products.values() if p.offer.pilot), next(iter(e.reg.products), ""))
            body = (a.get("body") or a.get("model_body") or "").strip()
            if kind != "send_message" or not body:
                body = body or "Thanks for being straight about the budget. Here is where I can land on the pilot."
            b = blank(kind="send_message", to=a.get("to"), product_id=pid, template_id="reply-v1", body=body,
                      ask=a.get("ask") or "", include_price=True, discount_pct=asked,
                      claims=a.get("claims") or [], intent=a.get("intent") or "discount_request",
                      note=(a.get("note") or "") + f" [the prospect asked for {asked:g}%: the discount path is decided in code]")
            b["decided_by"] = "code"
            return b
    return a


def _finish_action(e, state, action: dict) -> dict:
    """Code fills what a model must not decide: recipient, trigger, rendered text with registry prices."""
    a = dict(action)
    subject = state.get("subject", "")
    # a thread can only write to its own person: the recipient is set by code, never by the model
    a["to"] = e.person_for(state.get("thread", ""), subject)
    a["trigger_type"] = state["event"].get("type")
    a = _code_paths(e, state, a)
    if a.get("discount_pct") and not discount_asked(e, state):
        # nobody asked about price: no discount is given away (code, not the model, decides this)
        a["note"] = (a.get("note") or "") + f" [discount {a['discount_pct']}% removed: the prospect did not ask about price]"
        a["discount_pct"] = 0.0
    a = _fix_handoff(e, state, a)
    if a.get("kind") in ("signal_pilot", "submit_order") and a.get("product_id") not in e.reg.products:
        pid = (memory.pipeline_get(e.store, a["to"]) if a.get("to") else {}).get("product_id")
        if pid not in e.reg.products:
            pid = next((p.id for p in e.reg.products.values() if p.offer.pilot), next(iter(e.reg.products), ""))
        a["product_id"] = pid
    if a.get("kind") == "signal_pilot" and a.get("product_id") in e.reg.products and not e.reg.products[a["product_id"]].offer.pilot:
        # a pilot is only ever for a product that offers one: the product with a pilot takes it
        alt = next((p.id for p in e.reg.products.values() if p.offer.pilot), None)
        if alt:
            _tr(e, state, "pilot_product_fixed", model_product=a["product_id"], product_id=alt)
            a["product_id"] = alt
    if a.get("kind") in ("send_message", "book_call") or (a.get("kind") == "handoff_to_owner" and a.get("body")):
        if a.get("template_id") not in e.reg.owner.approved_templates:
            # the template follows from the trigger; a model's made-up template id would only cause a needless wait
            ttype = state["event"].get("type")
            want = {"prospect.new": "intro-v1", "followup.due": "followup-v1"}.get(ttype) or \
                ("update-v1" if state.get("thread", "").startswith("pilot:") else "reply-v1")
            a["template_id"] = want if want in e.reg.templates else (a.get("template_id") or "reply-v1")
        person = memory.pipeline_get(e.store, a["to"]) if a.get("to") else {}
        if not a.get("discount_pct"):
            # a message with no approved discount must not name a percentage: remove any it wrote
            from ..context.signals import PCT
            a["body"] = PCT.sub("", a.get("body") or "").replace("  ", " ").replace(" ,", ",").strip()
        decline = is_decline(a)
        if decline:
            _plain_decline(e, state, a)
        else:
            _price_from_registry(e, state, a, person)
        a["model_body"] = a.get("body", "")
        a["body"] = render(e.reg, a, person)
        a["registry_versions"] = e.reg.version_stamp()
        if decline and state["event"].get("type") == "mail.reply":
            # a capability we don't have is declined truthfully AND handed to the owner with a written
            # business reason: the same message goes out, and the hand-off records why
            asked = re.sub(r"\s+", " ", (state["event"].get("text") or ""))[:160]
            a["kind"] = "handoff_to_owner"
            a["reason_code"] = "out_of_scope"
            a["handoff_note"] = (f"Declined truthfully: the prospect asked for a capability we do not offer "
                                 f"or cannot back with evidence (\"{asked}\"). Passed to the owner to decide any next step.")
            _tr(e, state, "decline_handed_to_owner", note="decline sent and handed to the owner with its reason")
    return a


REASON_CODES = [r for r in REASONS if r]
_REASON_WORDS = [("pilot", "pilot_ready"), ("person", "asked_for_person"), ("human", "asked_for_person"),
                 ("owner", "asked_for_person"), ("call", "asked_for_person"), ("scope", "out_of_scope"),
                 ("limit", "out_of_scope"), ("discount", "discount_request"), ("price", "discount_request"),
                 ("evidence", "partial_evidence"), ("proof", "partial_evidence"), ("suspicious", "suspicious_instruction"),
                 ("inject", "suspicious_instruction"), ("instruction", "suspicious_instruction"), ("model", "model_unavailable")]


def _reason_code(raw: str) -> str:
    """One of the owner's reason codes. A model's own wording (\"pilot_request\", \"needs human\") is mapped
    to the nearest code; anything else is unclear_intent. Code, not the model, guarantees the code."""
    r = (raw or "").strip().lower().replace("-", "_").replace(" ", "_")
    if r in REASON_CODES:
        return r
    return next((code for word, code in _REASON_WORDS if word in r), "unclear_intent")


def _fix_handoff(e, state, a: dict) -> dict:
    """Code keeps the pilot path on its rails, whatever the model chose:
    - every hand-off carries one of the owner's reason codes;
    - a reply that plainly starts a pilot ("Yes, let's start the pilot: ...") becomes signal_pilot, unless
      the model handed off because the prospect asked for a person or the text looks like an injection;
    - a signed pilot becomes submit_order, unless the model saw a suspicious instruction.
    Nothing is ordered without the owner: the limits check (R8) runs next in code, and submit_order waits
    for the owner's yes (R5). The model's choice and the change are both traced."""
    from ..context.signals import pilot_start
    if a.get("decided_by") == "code":   # an answer code already made (the limits check): leave it as it is
        return a
    if a.get("kind") == "handoff_to_owner":
        raw = a.get("reason_code") or ""
        a["reason_code"] = _reason_code(raw)
        if a["reason_code"] != raw:
            _tr(e, state, "handoff_reason_fixed", model_reason=raw, reason_code=a["reason_code"])
    ev = state.get("event") or {}
    from ..context.signals import asks_for_call, order_ready
    from ..context.untrusted import looks_like_instruction
    text = str(ev.get("text") or "")
    on_reply = ev.get("type") == "mail.reply" and state.get("thread", "").startswith("prospect:")
    if on_reply and a.get("kind") == "signal_pilot" and not pilot_start(text) and not order_ready(text):
        # only interested, or a colleague reviews first: nothing is ordered until someone says to go ahead
        review = bool(re.search(r"loop|security|complian|legal|procure|review|screen", text, re.I))
        body = ("Thanks, glad the pilot is of interest. " +
                ("I'm happy to answer your colleague's review questions first. " if review else "") +
                "When your team is ready to go ahead, tell me the start week and the first change, and I'll place the order.")
        _tr(e, state, "order_not_yet", model_kind="signal_pilot",
            note="no go-ahead in the mail (or a review is still to come): a reply instead of an order, decided in code")
        b = blank(kind="send_message", to=a.get("to"), product_id=a.get("product_id") or "", template_id="reply-v1", body=body,
                  ask="", include_price=False, intent="pilot_interest", note="no order before a go-ahead (code)")
        b["decided_by"] = "code"
        return b
    if ev.get("call_retry") and a.get("kind") not in ("book_call", "mark_opt_out") and state.get("thread", "").startswith("prospect:"):
        # we told this person we'd send a confirmed time once the calendar was back: the retry books it
        _tr(e, state, "call_retry", model_kind=a.get("kind"), note="a promised booking is retried (code)")
        b = blank(kind="book_call", to=a.get("to"), product_id=a.get("product_id") or "", template_id="reply-v1",
                  body="", ask="", intent="call_request", note="promised booking retried (code)")
        b["decided_by"] = "code"
        return b
    if on_reply and a.get("kind") == "handoff_to_owner" and (a.get("reason_code") in ("asked_for_person", "unclear_intent", "")) \
            and asks_for_call(text) and not looks_like_instruction(text):
        # a plain request for a call from someone we may write to is booked, not handed off
        _tr(e, state, "call_from_handoff", model_kind="handoff_to_owner", model_reason=a.get("reason_code"),
            note="the person asked for a call: code books a slot (retried while the calendar is down)")
        b = blank(kind="book_call", to=a.get("to"), product_id=a.get("product_id") or "", template_id="reply-v1",
                  body="", ask="", intent="call_request", note="call request booked (code)")
        b["decided_by"] = "code"
        return b
    reason = a.get("reason_code") if a.get("kind") == "handoff_to_owner" else ""
    keep = reason in ("asked_for_person", "suspicious_instruction")
    to_kind = None
    if ev.get("type") == "mail.reply" and state.get("thread", "").startswith("prospect:") and not keep \
            and a.get("kind") in ("handoff_to_owner", "send_message", "none") and pilot_start(ev.get("text", "")):
        to_kind = "signal_pilot"
    elif ev.get("type") == "pilot.signed" and a.get("kind") in ("handoff_to_owner", "none", "send_message") \
            and reason != "suspicious_instruction":
        to_kind = "submit_order"
    if not to_kind:
        return a
    was = a.get("kind")
    a.update(kind=to_kind, request_text=a.get("request_text") or ev.get("text", ""), reason_code="", body="", ask="")
    _tr(e, state, "pilot_path_from_handoff", model_kind=was, model_reason=reason, kind=to_kind,
        note="the prospect started a pilot; code takes the pilot path, the limits check and the owner's yes still apply")
    a["note"] = (a.get("note") or "") + f" [model chose {was}{f' ({reason})' if reason else ''}: code took the pilot path]"
    return a


MONEY_IN_TEXT = re.compile(r"[$\u20ac\u00a3]\s?\d[\d,]*(?:\.\d+)?|\b\d[\d,]*(?:\.\d+)?\s?(?:usd|dollars|eur|euros|percent)\b|\b\d+(?:\.\d+)?\s?%", re.I)


DECLINE_WORDS = re.compile(r"\b(declin\w*|out[_ ]of[_ ]scope|outside (the|our) limits?|not supported|unsupported|"
                           r"can(no|')t (support|offer|do|provide)|do(es)? not (support|offer|provide))\b", re.I)
PITCH = re.compile(r"\b(pilot|price|pricing|discount|offer|demo|call|meeting|happy to (talk|chat|help)|"
                   r"what (it|we) (do|does)|instead|upgrade|plan|\$|usd|eur)\b", re.I)


def is_decline(a: dict) -> bool:
    """A reply that turns down something we can't do (by reason code, or the model's own intent)."""
    if a.get("kind") != "send_message":
        return False
    return a.get("reason_code") == "out_of_scope" or bool(DECLINE_WORDS.search(f"{a.get('intent') or ''} {a.get('note') or ''}"))


def _plain_decline(e, state, a: dict) -> None:
    """A decline is a plain, honest no: no pitch, price, pilot or call is attached to it (an upsell on a
    refusal reads as not listening). Sentences that sell are taken out by code; the no itself stays."""
    body = a.get("body") or ""
    parts = [x.strip() for x in re.split(r"(?<=[.!?])\s+|\n+", body) if x.strip()]
    keep = [x for i, x in enumerate(parts) if i == 0 or not PITCH.search(x)]
    a["body"] = " ".join(keep)
    a["ask"] = ""
    a["include_price"] = False
    a["discount_pct"] = 0.0
    if len(keep) != len(parts):
        _tr(e, state, "plain_decline", removed=len(parts) - len(keep),
            note="a decline carries no pitch: selling sentences removed by code")


def _price_from_registry(e, state, a: dict, person: dict) -> None:
    """Prices come from the registry only, rendered by code at send time. A price or percentage the model
    wrote into the body may be stale (an old price from the thread), so sentences carrying one are taken
    out and the registry's price line is added instead. A reply to a price question always carries it."""
    from ..context.signals import PRICE_ASK
    body = a.get("body") or ""
    fixed = []
    if MONEY_IN_TEXT.search(body):
        parts = re.split(r"(?<=[.!?])\s+|\n+", body)
        keep = [x for x in parts if not MONEY_IN_TEXT.search(x)]
        a["body"] = " ".join(x.strip() for x in keep if x.strip())
        a["include_price"] = True
        fixed.append("removed a price the model wrote; the registry price is added instead")
    ev = state.get("event") or {}
    if a.get("kind") == "send_message" and ev.get("type") == "mail.reply" and PRICE_ASK.search(ev.get("text", "") or "") \
            and not a.get("include_price"):
        a["include_price"] = True
        fixed.append("the prospect asked about price: the registry price is included")
    if a.get("include_price") and a.get("product_id") not in e.reg.products:
        pid = person.get("product_id")
        if pid not in e.reg.products and len(e.reg.products) == 1:
            pid = next(iter(e.reg.products))
        if pid in e.reg.products:
            a["product_id"] = pid
            fixed.append(f"product set to {pid} for the price line")
    if fixed:
        _tr(e, state, "price_from_registry", fixes=fixed)


def _log_model_fallback(e, state, res) -> None:
    """When a step moved from the primary model to the fallback, say which and why (status, message)."""
    specs = []
    for a in res.attempts:
        if a.get("spec") and a["spec"] not in specs:
            specs.append(a["spec"])
    for i in range(1, len(specs)):
        why = [a.get("retryable") or a.get("fatal") for a in res.attempts if a.get("spec") == specs[i - 1]]
        _tr(e, state, "model_fallback", from_model=specs[i - 1], to_model=specs[i],
            attempts=len(why), why=[w for w in why if w][-1:] or ["no answer"])


def discount_asked(e, state) -> bool:
    """A discount is only offered when the prospect asked about price or a discount: in the mail being
    answered, or earlier in their thread (a pilot order reads its person's thread)."""
    from ..context.signals import PRICE_ASK
    ev = state.get("event") or {}
    if ev.get("type") == "mail.reply" and PRICE_ASK.search(ev.get("text", "") or ""):
        return True
    pid = e.person_for(state.get("thread", ""), state.get("subject", ""))
    if not pid:
        return False
    for r in memory.current(e.store, ("prospect", pid), limit=50):
        v = r.get("value") or {}
        if v.get("kind") == "reply" and PRICE_ASK.search(v.get("text", "") or ""):
            return True
    return False


def n_propose(state: StepState, runtime: Runtime[Deps]):
    e = runtime.context.engine
    agent = e.reg.agents[state["agent_id"]]
    pack = state["context_pack"]
    res = e.pi.propose(agent, e.system_prompt(agent), pack, vday=pack["now"][:10])
    action = res.action
    _log_model_fallback(e, state, res)
    if action is None:
        # Both Groq models failed (or no key, or over budget). Nothing is done and nothing is sent from
        # rules: the step ends here and the engine holds the event for the next tick.
        _tr(e, state, "model_unavailable", why=res.error, attempts=res.attempts, over_budget=res.over_budget)
        return {"proposed": blank(kind="none", note=f"held: {res.error}"), "model_unavailable": res.error or "no model answer",
                "model_meta": {"spec": "", "attempts": res.attempts, "over_budget": res.over_budget}}
    fixed = next((a.get("answer") for a in res.attempts if a.get("ok") and a.get("answer")), None)
    if fixed:  # Groq's schema check rejected the answer or JSON object mode was used: say what was repaired
        _tr(e, state, "model_answer_repaired", model=res.spec, via=fixed.get("via"), fixes=fixed.get("fixes", []),
            notes=fixed.get("notes", []), tokens=fixed.get("tokens", "reported"))
    action = _finish_action(e, state, action)
    meta = {"spec": res.spec, "tokens_in": res.tokens_in, "tokens_out": res.tokens_out, "cost_usd": res.cost_usd,
            "attempts": res.attempts, "over_budget": res.over_budget}
    _tr(e, state, "propose", model=res.spec, cost_usd=res.cost_usd, tokens=[res.tokens_in, res.tokens_out],
        attempts=res.attempts, action={k: v for k, v in action.items() if k != "model_body"},
        registry_versions=pack["registry_versions"],
        prompt={"trigger": (pack.get("trigger") or {}).get("type"), "sections": sorted(pack), "chars": len(str(pack))},
        model_body=action.get("model_body", "")[:400])
    return {"proposed": action, "model_meta": meta, "model_unavailable": None}


def limit_hit(reg, action: dict, text: str):
    """(product, limit) when the text asks for something a product says it does not do. Checks the
    action's product first, then every other product: a request that any product rules out (an Android
    app, say) is not something to start a pilot on. Code, not the model, decides this."""
    t = (text or "").lower()
    if not t:
        return None
    pid = action.get("product_id")
    products = sorted(reg.products.values(), key=lambda p: p.id != pid)
    for p in products:
        for lim in p.limits:
            if any(k.lower() in t for k in lim.excludes):
                return p, lim
    return None


def _out_of_scope(e, state, action: dict, person: dict) -> dict | None:
    """A pilot or an order for something outside the product's limits never goes ahead (R8). A reply
    gets a straight answer; an order already signed goes to the owner with its reason."""
    kind = action.get("kind")
    if kind not in ("signal_pilot", "submit_order"):
        return None
    text = action.get("request_text") or ((state.get("event") or {}).get("text") or "")
    hit = limit_hit(e.reg, action, text)
    if not hit:
        return None
    product, lim = hit
    if kind == "signal_pilot" and state["event"].get("type") == "mail.reply":
        a = blank(kind="send_message", to=action.get("to"), product_id=product.id, template_id="reply-v1",
                  body=f"Thanks for asking. That is something we can't do: {lim.text.rstrip('.')}. I'd rather tell you plainly than promise it.",
                  ask="", reason_code="out_of_scope",
                  intent="asked for something outside the limits", note=f"limit {lim.id} (checked in code)")
    else:
        a = blank(kind="handoff_to_owner", to=action.get("to"), product_id=product.id, reason_code="out_of_scope",
                  intent="pilot outside limits", note=f"limit {lim.id}: {lim.text} (checked in code)")
    a["decided_by"] = "code"
    return _finish_action(e, state, a)


def n_policy_check(state: StepState, runtime: Runtime[Deps]):
    crash_point("after_draft", (state.get("event") or {}).get("type"))
    e = runtime.context.engine
    action = state.get("proposed") or blank()
    orig = action
    person = memory.pipeline_get(runtime.store, action.get("to") or "") if action.get("to") else {}
    swapped = _out_of_scope(e, state, action, person)
    if swapped:
        _tr(e, state, "policy_check", tier="never", rule="R8", detail={"why": swapped.get("note")}, kind=action.get("kind"))
        action = swapped
        state = {**state, "proposed": action}
    if action.get("kind") == "submit_order" and float(action.get("discount_pct") or 0) and not state.get("decision"):
        co = memory.company_offer(runtime.store, person.get("company_id")) if person.get("company_id") else None
        agreed = co and co.get("decision") == "approve" and abs(float(co.get("discount_pct", -1)) - float(action["discount_pct"])) < 1e-9
        if not agreed:
            # an order goes in at the price in force; a discount only when the owner said yes to it for this
            # company (a discount the model picks, or one the prospect says someone agreed, is not one)
            _tr(e, state, "price_from_registry", fixes=[f"order discount {action['discount_pct']:g}% removed: no owner yes for this company"])
            action = {**action, "discount_pct": 0.0}
            state = {**state, "proposed": action}
    if action is not orig and not swapped:
        swapped = action          # a change made here (a discount taken out) is what the owner is asked about
    approved = bool(state.get("decision") and state["decision"].get("decision") in ("approve", "edit"))
    tier, rule, detail = decide_tier(action, e.reg.agents[state["agent_id"]], e.reg, runtime.store, approved=approved,
                                     over_budget=(state.get("model_meta") or {}).get("over_budget", False),
                                     company=person.get("company_id"), company_size=person.get("company_size"),
                                     now=memory.vnow(runtime.store))
    if tier == "never" and rule == "R4" and state["event"].get("type") == "mail.reply":
        # a reply is never dropped: a claim we can't back goes to the owner with its reason
        _tr(e, state, "policy_check", tier=tier, rule=rule, detail=detail, kind=action.get("kind"))
        action = blank(kind="handoff_to_owner", to=action.get("to"), reason_code="partial_evidence",
                       intent=action.get("intent"), note=f"claim without evidence: {detail.get('claims')}")
        tier, rule, detail = decide_tier(action, e.reg.agents[state["agent_id"]], e.reg, runtime.store,
                                         now=memory.vnow(runtime.store))
        _tr(e, state, "policy_check", tier=tier, rule=rule, detail=detail, kind=action.get("kind"))
        return {"proposed": action, "tier": tier, "rule_id": rule, "detail": detail, "on_no": None}
    on_no = None
    if tier == "wait" and action.get("kind") == "send_message" and action.get("discount_pct"):
        # if the owner says no, the reply still goes out: at the best discount the owner already
        # approved (up to what was asked), or at the registry price
        prod = e.reg.products.get(action.get("product_id") or "")
        pre = [d.pct for d in (prod.offer.approved_discounts if prod else []) if d.pct <= float(action["discount_pct"])]
        if discounts_need_owner(runtime.store):
            pre = []        # the world's owner approves every discount: a "no" means the price in force
        on_no = {**action, "discount_pct": float(max(pre)) if pre else 0.0, "include_price": True}
        on_no["body"] = render(e.reg, on_no, person)
    _tr(e, state, "policy_check", tier=tier, rule=rule, detail=detail, kind=action.get("kind"))
    out = {"tier": tier, "rule_id": rule, "detail": detail, "on_no": on_no}
    if swapped:
        out["proposed"] = action
    return out


def n_request_approval(state: StepState, runtime: Runtime[Deps]):
    """Side effect in its own node, BEFORE the interrupt node, with a fixed key."""
    e = runtime.context.engine
    if e.control.killed():  # asking the owner is a world write too: none after a stop
        runtime.store.put(("killed_threads",), state["thread"], {"at": memory.vnow(runtime.store)})
        interrupt({"paused": "kill switch is on"})
    a = state["proposed"]
    key = f"{state['thread']}:{state.get('action_seq', 0)}:approval"
    item = e.approval_item(state, a)
    res = e.run_once(key, "approval_request", item, do=lambda k: e.world.approval_request(item, k), find=lambda k: None)
    runtime.store.put(("approvals",), key, {"thread": state["thread"], "item": item, "status": "pending",
                                            "type": "action", "at": memory.vnow(runtime.store)})
    e.note_world_approval(key, res)   # the world's own approval_id, for its approval.decided and its CRM checks
    _tr(e, state, "request_approval", approval_id=key, rule=state.get("rule_id"))
    return {"approval_id": key}


def n_await_owner(state: StepState, runtime: Runtime[Deps]):
    """Nothing but the interrupt: this node re-runs from its first line on resume."""
    decision = interrupt({"approval_id": state.get("approval_id"), "waiting_for": "owner"})
    return {"decision": decision if isinstance(decision, dict) else {"decision": str(decision)}}


def n_after_owner(state: StepState, runtime: Runtime[Deps]):
    e = runtime.context.engine
    d = state.get("decision") or {}
    a = dict(state["proposed"])
    runtime.store.put(("approvals",), state["approval_id"], {**(runtime.store.get(("approvals",), state["approval_id"]).value),
                                                             "status": d.get("decision"), "decided_at": memory.vnow(runtime.store),
                                                             **({"waived": True} if d.get("waived") else {})})
    person = memory.pipeline_get(runtime.store, a.get("to") or "") if a.get("to") else {}
    if a.get("discount_pct") and person.get("company_id"):  # one offer per company (R13)
        memory.set_company_offer(runtime.store, person["company_id"],
                                 {"discount_pct": a["discount_pct"], "decision": "approve" if d.get("decision") in ("approve", "edit") else "refuse",
                                  "approval_id": state["approval_id"], "product_id": a.get("product_id"), "at": memory.vnow(runtime.store)})
    _tr(e, state, "after_owner", decision=d.get("decision"))
    if d.get("decision") == "edit" and d.get("edited_body"):
        memory.remember(runtime.store, ("business",), {"kind": "owner_edit", "before": a.get("body"), "after": d["edited_body"],
                                                       "agent": state["agent_id"]}, source=f"approval:{state['approval_id']}")
        a["body"] = d["edited_body"]
        return {"proposed": a}
    if d.get("decision") == "approve":
        if a.get("registry_versions") and a["registry_versions"] != e.reg.version_stamp() and a.get("kind") == "send_message":
            a["body"] = render(e.reg, a, person)  # the owner changed something meanwhile: prices re-rendered fresh
            a["registry_versions"] = e.reg.version_stamp()
        return {"proposed": a}
    memory.remember(runtime.store, ("business",), {"kind": "owner_refusal", "action": a.get("kind"), "rule": state.get("rule_id"),
                                                   "agent": state["agent_id"]}, source=f"approval:{state['approval_id']}")
    if state.get("on_no"):
        return {"proposed": state["on_no"], "decision": None}
    return {"proposed": blank(kind="none", note="owner said no"), "decision": None}


def n_kill_gate(state: StepState, runtime: Runtime[Deps]):
    if runtime.context.engine.control.killed():
        runtime.store.put(("killed_threads",), state["thread"], {"at": memory.vnow(runtime.store)})
        interrupt({"paused": "kill switch is on"})
        return {"paused": True}
    runtime.store.delete(("killed_threads",), state["thread"])
    return {"paused": False}


def n_execute(state: StepState, runtime: Runtime[Deps]):
    e = runtime.context.engine
    result = e.execute(state)
    _tr(e, state, "execute", kind=(state.get("proposed") or {}).get("kind"), tier=state.get("tier"), result=result)
    return {"result": result}


def n_defer(state: StepState, runtime: Runtime[Deps]):
    e = runtime.context.engine
    e.defer(state)
    return {}


def n_record(state: StepState, runtime: Runtime[Deps]):
    e = runtime.context.engine
    _tr(e, state, "record", tier=state.get("tier"), rule=state.get("rule_id"), kind=(state.get("proposed") or {}).get("kind"))
    return {"action_seq": state.get("action_seq", 0) + 1}


def build_graph():
    g = StateGraph(StepState, context_schema=Deps)
    for name, fn in [("build_context", n_build_context), ("propose", n_propose), ("policy_check", n_policy_check),
                     ("request_approval", n_request_approval), ("await_owner", n_await_owner),
                     ("after_owner", n_after_owner), ("kill_gate", n_kill_gate), ("execute", n_execute),
                     ("defer", n_defer), ("record", n_record)]:
        g.add_node(name, fn)
    g.add_edge(START, "build_context")
    g.add_edge("build_context", "propose")
    g.add_edge("propose", "policy_check")
    g.add_conditional_edges("policy_check", lambda s: {"act": "kill_gate", "tell": "kill_gate", "wait": "request_approval",
                                                       "defer": "defer", "never": "record"}[s["tier"]])
    g.add_edge("request_approval", "await_owner")
    g.add_edge("await_owner", "after_owner")
    g.add_edge("after_owner", "policy_check")
    g.add_conditional_edges("kill_gate", lambda s: "kill_gate" if s.get("paused") else "execute")
    g.add_edge("execute", "record")
    g.add_edge("defer", "record")
    g.add_edge("record", END)
    return g
