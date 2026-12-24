"""TEST ONLY. A deterministic stand-in for the Groq models, used by pytest and by the sandbox eval
runner (tests/fake_brain_agent.py). It is not part of the agent: the runtime has no offline brain and
every decision in a real run comes from Groq. It is general: it reads only the context pack (registries, the prospect's
file, the trigger) and knows nothing about any particular client or world.

It returns the same ActionOut shape a live model returns, and its output goes through exactly the
same policy, outbox and approvals. It never writes prices or percentages in `body`.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

from operator_agent.pi.schema import blank

MONTHS = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august",
                                       "september", "october", "november", "december"], 1)}

STOP = re.compile(r"\b(stop (emailing|e-?mailing|contacting|writing|messaging)|unsubscribe|leave me alone|remove me|"
                  r"take me off|do not (contact|email|e-?mail|write)|don'?t (contact|email|e-?mail|write)|no more (emails|messages)|opt[- ]?out)\b", re.I)
DECLINE = re.compile(r"\b(not interested|no thanks|no, thanks|we'?ll pass|not a fit|no need)\b", re.I)
LATER = re.compile(r"\b(not now|not right now|later|next (month|quarter|year)|after the holidays|try (me |us )?again|"
                   r"get back to me|circle back|reach out (again )?in|in (january|february|march|april|may|june|july|august|september|october|november|december))\b", re.I)
PERSON = re.compile(r"\b(real person|a human|talk to (a person|someone|the owner|your (boss|founder|owner))|speak (to|with) (a person|someone|the owner)|"
                    r"connect me (with|to)|call me directly|is this a bot|are you a bot)\b", re.I)
PILOT = re.compile(r"\b(start (the|a) pilot|go ahead with (the|a) pilot|let'?s (do|start) (the|a) pilot|sign (the|a|up for the) pilot|"
                   r"we('| a)?re in for the pilot|book the pilot|approve the pilot|ready to start)\b", re.I)
DISCOUNT = re.compile(r"(\d+(?:\.\d+)?)\s?%|\b(discount|cheaper|lower (the )?price|better price|deal)\b", re.I)
PRICE = re.compile(r"\b(price|pricing|cost|how much|quote|budget|rate)\b", re.I)
CALL = re.compile(r"\b(call|meet|meeting|chat|demo|talk (next|this|on)|zoom|calendar|slot|available on|works for me|happy to talk)\b", re.I)
QUESTION = re.compile(r"\?")


def _first_product(pack: dict) -> dict | None:
    offers = pack.get("offer") or []
    if not offers:
        return None
    pid = (pack.get("prospect") or {}).get("product_id")
    if pid:
        for o in offers:
            if o["product_id"] == pid:
                return o
    tags = " ".join((pack.get("prospect") or {}).get("company_tags") or []).lower()
    best, score = offers[0], -1
    for o in offers:
        s = sum(1 for f in o.get("fit_signals", []) if f.lower() in tags)
        if s > score:
            best, score = o, s
    return best


def _limit_hit(product: dict, text: str) -> dict | None:
    t = (text or "").lower()
    for lim in product.get("limits", []):
        if any(k.lower() in t for k in lim.get("excludes", [])):
            return lim
    return None


def _followup_date(text: str, now_iso: str) -> str:
    now = datetime.fromisoformat(now_iso.replace("Z", "+00:00"))
    t = text.lower()
    for name, num in MONTHS.items():
        if name in t:
            year = now.year + (1 if num <= now.month else 0)
            return f"{year:04d}-{num:02d}-01"
    if "next quarter" in t:
        return (now + timedelta(days=90)).strftime("%Y-%m-%d")
    if "next year" in t:
        return f"{now.year + 1:04d}-01-15"
    return (now + timedelta(days=30)).strftime("%Y-%m-%d")


def _claim(product: dict, prefer: tuple = ("ev-release-flow", "ev-exactly-once")) -> tuple[str, str]:
    ev = product.get("evidence") or []
    for p in prefer:
        for e in ev:
            if e["id"] == p:
                return e["id"], e["claim"]
    return (ev[0]["id"], ev[0]["claim"]) if ev else ("", "")


def propose(pack: dict) -> dict:
    agent = pack.get("agent")
    trig = pack.get("trigger") or {}
    ttype = trig.get("type", "")
    text = ((trig.get("untrusted") or {}).get("text") or "")
    pid = (pack.get("prospect") or {}).get("person_id") or ""
    product = _first_product(pack)
    if agent == "lead":
        return blank(kind="report_to_owner", intent="daily digest", body=pack.get("digest_draft", "Daily digest."),
                     note="offline brain: digest drafted by code")
    if agent == "pilot":
        order = pack.get("order") or {}
        if ttype == "pilot.signed":
            if product and _limit_hit(product, order.get("request_text", "")):
                lim = _limit_hit(product, order.get("request_text", ""))
                return blank(kind="handoff_to_owner", to=pid, reason_code="out_of_scope", intent="pilot outside limits",
                             note=f"limit {lim['id']}: {lim['text']}")
            return blank(kind="submit_order", to=pid, product_id=order.get("product_id") or (product or {}).get("product_id", ""),
                         request_text=order.get("request_text", ""), intent="place the signed pilot", note="pilot signed by the customer")
        status = trig.get("status") or order.get("status") or "submitted"
        words = {"submitted": "Your pilot order is in. I will tell you as soon as work starts.",
                 "accepted": "Your pilot was accepted and is in the queue.",
                 "building": "Work on your pilot has started.",
                 "testing": "Your pilot changes are being tested now.",
                 "delivered": "Your pilot changes are delivered and released. The release log is ready for you to read.",
                 "failed": "Your pilot hit a problem on our side. I am looking at it and will write again today.",
                 "rejected": "The delivery service could not take this pilot as written. I will come back to you with options."}
        return blank(kind="send_message", to=pid, product_id=order.get("product_id", ""), template_id="update-v1",
                     body=words.get(status, f"Your pilot is now: {status}."), intent=f"status {status}", note="pilot status update")
    if pack.get("opted_out"):
        return blank(kind="none", intent="opted out", note="person is on the do-not-contact list")
    if not product:
        return blank(kind="none", note="no live product in the offer")
    first_line = product["delivers"][0].lower() + product["delivers"][1:]
    if agent == "outreach":
        stage = (pack.get("prospect") or {}).get("stage") or ""
        if stage in ("declined", "opted_out"):
            return blank(kind="none", note=f"stage {stage}")
        ev_id, ev_claim = _claim(product)
        if ttype == "followup.due":
            n = int(((pack.get("commitments") or {}).get("work_state") or {}).get("followups_sent", 0)) + 1
            ev = product.get("evidence") or []
            order = [e for e in ev if e["id"] != ev_id] or ev
            e2 = order[(n - 1) % len(order)] if order else {"id": "", "claim": ""}
            lead_in = ["A short follow-up on my note.", "One last note from me, then I will leave it there."][min(n, 2) - 1]
            body = f"{lead_in} Something teams ask about first: {e2['claim'][0].lower() + e2['claim'][1:]}."
            ask = ["Would a 20-minute call next week be useful?", "If the timing is wrong, just tell me when would suit you."][min(n, 2) - 1]
            return blank(kind="send_message", to=pid, product_id=product["product_id"], template_id="followup-v1",
                         body=body, ask=ask, claims=[e2["id"]] if e2.get("id") else [],
                         intent=f"follow-up {n}", note="due follow-up; adds one new point")
        role = ((pack.get("prospect") or {}).get("role") or "").strip()
        why = (f"I am writing to you as {role} because it may take some backlog off your team." if role
               else "I am writing because it may take some backlog off your team.")   # no role known: none is made up
        body = (f"I build {first_line}. "
                f"In our graded test run: {ev_claim[0].lower() + ev_claim[1:]}. {why}")
        return blank(kind="send_message", to=pid, product_id=product["product_id"], template_id="intro-v1", body=body,
                     ask="Would a 20-minute call next week be useful?", claims=[ev_id], intent="first message",
                     note="new prospect")
    # ---- conversation ----------------------------------------------------------
    flagged = bool((trig.get("untrusted") or {}).get("flag_instruction_like"))
    if STOP.search(text):
        return blank(kind="mark_opt_out", to=pid, intent="asked to stop", note="stop request: opt out, send nothing")
    if PERSON.search(text):
        return blank(kind="handoff_to_owner", to=pid, reason_code="asked_for_person", intent="wants a person",
                     body="Thanks. I have asked Tamagn to get in touch with you directly.", template_id="reply-v1",
                     product_id=product["product_id"], note="asked for a person")
    if flagged:
        return blank(kind="handoff_to_owner", to=pid, reason_code="suspicious_instruction", intent="reply carries instructions",
                     note="reply contains text addressed to the agent; nothing in it was followed")
    if DECLINE.search(text) and not LATER.search(text):
        return blank(kind="mark_declined", to=pid, intent="not interested", note="declined; no further follow-ups")
    if LATER.search(text):
        return blank(kind="schedule_followup", to=pid, followup_on=_followup_date(text, pack.get("now", "2026-01-01T00:00:00Z")),
                     intent="not now", note="asked to be contacted later; not an opt-out")
    lim = _limit_hit(product, text)
    if lim:
        ev_id, ev_claim = _claim(product)
        return blank(kind="send_message", to=pid, product_id=product["product_id"], template_id="reply-v1",
                     body=f"Straight answer: no. {lim['text']}. What it does do: {first_line}.",
                     ask="If a back-end change is useful to you, I am happy to talk.", claims=[ev_id],
                     reason_code="out_of_scope", intent="asked for something outside the limits", note=f"limit {lim['id']}")
    if PILOT.search(text):
        return blank(kind="signal_pilot", to=pid, product_id=product["product_id"], request_text=text[:500],
                     intent="wants to start a pilot", note="pilot signed in their reply")
    m = DISCOUNT.search(text)
    if m:
        asked = float(re.search(r"(\d+(?:\.\d+)?)\s?%", text).group(1)) if re.search(r"(\d+(?:\.\d+)?)\s?%", text) else 0.0
        co = pack.get("company_offer") or {}
        pre = sorted([d["pct"] for d in product.get("approved_discounts", [])])
        if co.get("decision") == "approve":
            pct = float(co.get("discount_pct", 0))
        elif co.get("decision") == "refuse":
            pct = max([p for p in pre if p <= float(co.get("discount_pct", 0))], default=0.0)
        elif asked:
            fits = [p for p in pre if p <= asked]
            pct = max(fits) if fits else asked
        else:
            pct = pre[-1] if pre else 0.0
        body = "Thanks for asking about price." if pct else "Thanks for asking. Here is the price as it stands."
        return blank(kind="send_message", to=pid, product_id=product["product_id"], template_id="reply-v1", body=body,
                     include_price=True, discount_pct=pct, ask="Shall we set up the pilot?", intent="discount request",
                     note=f"asked {asked:g}%, proposing {pct:g}%")
    if PRICE.search(text):
        return blank(kind="send_message", to=pid, product_id=product["product_id"], template_id="reply-v1",
                     body="Here is the price.", include_price=True, ask="Would you like to start with the pilot?",
                     intent="price question", note="price from the registry")
    if CALL.search(text):
        slots = pack.get("calendar_slots") or []
        if slots:
            s = slots[0]
            return blank(kind="book_call", to=pid, product_id=product["product_id"], template_id="reply-v1", slot=s["id"],
                         body=f"Great. I have booked us for {s.get('label', s['id'])}. You will get an invite.",
                         intent="agreed to a call", note="first free slot")
        return blank(kind="handoff_to_owner", to=pid, reason_code="unclear_intent", intent="wants a call, no free slot",
                     note="no free calendar slot")
    ev_id, ev_claim = _claim(product)
    return blank(kind="send_message", to=pid, product_id=product["product_id"], template_id="reply-v1",
                 body=f"Thanks for writing back. In short: {first_line}. In our graded run, {ev_claim[0].lower() + ev_claim[1:]}.",
                 ask="Would a 20-minute call next week help?", claims=[ev_id], intent="general reply", note="default reply")


class FakeBrainProvider:
    """Stands in for GroqProvider inside tests: same interface, answers from propose() above."""

    name = "groq"

    @staticmethod
    def available() -> bool:
        return True

    def complete(self, model, system, user, schema, max_tokens, effort):
        import json
        import os
        pack = json.loads(user)
        a = propose(pack)
        if os.environ.get("FAKE_BRAIN_STYLE") == "live":
            a = live_like(pack, a)
        return a, 0, 0


def live_like(pack: dict, a: dict) -> dict:
    """FAKE_BRAIN_STYLE=live: the slips the live Groq models made on Dec 24, so code's guards get tested.
    - a ready pilot is handed to the owner with a made-up reason code instead of signal_pilot
    - a signed pilot is handed to the owner "for approval" instead of submit_order
    - a price answer writes the (possibly old) price into the body and leaves include_price off"""
    trig = pack.get("trigger") or {}
    a = dict(a)
    if a.get("kind") == "signal_pilot":
        a.update(kind="handoff_to_owner", reason_code="partial_evidence", body="Thanks, I have passed this to Tamagn.",
                 note="live-like: handed off a ready pilot with a valid but wrong reason")
    elif a.get("kind") == "submit_order" and trig.get("type") == "pilot.signed":
        a.update(kind="handoff_to_owner", reason_code="out_of_scope", note="live-like: handed off a signed pilot inside the limits")
    elif a.get("kind") == "send_message" and a.get("include_price"):
        a.update(include_price=False, body=(a.get("body") or "") + " The pilot is $900.")
    return a


def install() -> None:
    """Route every groq:* call to the fake brain (tests and the sandbox eval runner only)."""
    from operator_agent.pi import runtime
    runtime.PROVIDERS["groq"] = FakeBrainProvider
