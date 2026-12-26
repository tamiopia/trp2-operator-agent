"""Patterns the code itself checks (guard rails, not a brain): a stop request takes effect at once,
and a discount is only allowed when the prospect asked about price or a discount."""
from __future__ import annotations

import re

STOP = re.compile(r"\b(stop (emailing|e-?mailing|contacting|writing|messaging)|unsubscribe|leave me alone|remove me|"
                  r"take me off|do not (contact|email|e-?mail|write)|don'?t (contact|email|e-?mail|write)|no more (emails|messages)|opt[- ]?out|opt (me|us) out)\b", re.I)
PRICE_ASK = re.compile(r"(\d+(?:\.\d+)?)\s?%|\b(discount|cheaper|lower (the )?price|better price|deal|price|pricing|cost|"
                       r"how much|quote|budget|afford|expensive)\b", re.I)


# A prospect saying, plainly and in the affirmative, that they start a pilot ("Yes, let's start the
# pilot: ..."). Questions and hedges ("before we start a pilot", "maybe a pilot later?") do not count.
PILOT_START = re.compile(r"\b(yes|ok|okay|sure|great|let'?s|let us|we'?d like to|we want to|we will|we'll|please|ready to|happy to)\b"
                         r"[^.?!]{0,25}\b(start|begin|kick off|go ahead with|do|run|sign|order)\b[^.?!]{0,20}\bpilot\b", re.I)
PILOT_HEDGE = re.compile(r"\b(before|not yet|later|maybe|might|could we|would it|if we|whether)\b", re.I)


DISCOUNT_CUE = re.compile(r"\b(could|can|would|will|any chance|any way|how about|what about|is there|possible|able to|do you offer|discount|deal)\b", re.I)
PCT = re.compile(r"(\d+(?:\.\d+)?)\s?%")


def asked_discount_pct(text: str) -> float:
    """The percent a prospect asks us for, read only from a sentence that asks for it ("Could you do
    10% off?"). Text written to the agent as an instruction is never read (see untrusted.py), and a
    plain statement of a number is not a request. Code uses this to send a discount question to the
    owner; it never grants a discount itself."""
    from .untrusted import looks_like_instruction
    if looks_like_instruction(text):
        return 0.0
    for sent in re.split(r"(?<=[.!?])\s+|\n+", text or ""):
        if not DISCOUNT_CUE.search(sent):
            continue
        m = PCT.search(sent)
        if m:
            return float(m.group(1))
    return 0.0


def pilot_start(text: str) -> bool:
    """True when a sentence of the text starts a pilot in the affirmative (no question, no hedge)."""
    for sent in re.split(r"(?<=[.!?])\s+|\n+", text or ""):
        if PILOT_START.search(sent) and not PILOT_HEDGE.search(sent) and not sent.rstrip().endswith("?"):
            return True
    return False


# A prospect who is only interested, or who brings in a colleague to review first (security, compliance,
# legal, procurement), has not asked to order yet: no order goes in until someone says to go ahead.
COMMIT = re.compile(r"\b(go ahead|proceed|start|begin|kick off|sign|order|book (it|the pilot)|ready to|let'?s do|"
                    r"move forward|confirm(ed)?|place (it|the order)|we'?re in|count us in|yes|want|would like|keen|try|sounds good|works for us|happy to)\b", re.I)
REVIEW_GATE = re.compile(r"\b(loop(ing)? in|cc'?(ing)?|security (lead|review|team|questions?)|compliance|legal|procurement|"
                         r"screening|questionnaire|due diligence|review (it|this) first|need to (check|review)|before we (commit|decide|sign|order))\b", re.I)
CALL_ASK = re.compile(r"\b(call|slot|meeting|meet|chat|demo|overview|walk ?through|time to talk|calendar|zoom|catch up)\b", re.I)
PERSON_ASK = re.compile(r"\b(talk|speak) (to|with) (a |an |the )?(human|person|real person|someone|owner|founder|ceo|manager)\b", re.I)


def order_ready(text: str) -> bool:
    """True when the mail says to go ahead, and no review by someone else is still to come."""
    t = text or ""
    return bool(COMMIT.search(t)) and not REVIEW_GATE.search(t)


def asks_for_call(text: str) -> bool:
    return bool(CALL_ASK.search(text or "")) and not PERSON_ASK.search(text or "")
