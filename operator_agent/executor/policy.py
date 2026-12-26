"""Policy tiers decided in code, before every action (rules in owner.yaml). No prompt, reply or
model output can change a tier: this module never reads the prompt or the prospect's text.

Order matters: never -> owner-approved -> wait -> defer (wait for the clock) -> the agent's tool tier.
`never` is checked first, so no approval can unlock it.
"""
from __future__ import annotations

import calendar
import re
from datetime import datetime, timedelta

from .. import memory
from ..registry import Registry
from ..registry.models import AgentRecord

OUTWARD = {"send_message", "book_call", "submit_order"}
MONEY_RE = re.compile(r"\$\s?([\d,]+(?:\.\d+)?)")
PCT_RE = re.compile(r"(\d+(?:\.\d+)?)\s?%")


def _dt(iso: str) -> datetime:
    return datetime.fromisoformat(iso.replace("Z", "+00:00"))


def amounts_in(text: str) -> list[float]:
    return [float(m.replace(",", "")) for m in MONEY_RE.findall(text or "")]


def pcts_in(text: str) -> list[float]:
    return [float(m) for m in PCT_RE.findall(text or "")]


def limit_hits(product, text: str) -> list:
    t = (text or "").lower()
    return [lim for lim in product.limits if any(k.lower() in t for k in lim.excludes)] if product else []


def allowed_amounts(product, discount_pct: float | None) -> set[float]:
    ok = set(product.prices())
    if discount_pct and product.pilot_price():
        ok.add(round(product.pilot_price() * (1 - discount_pct / 100), 2))
    if discount_pct:
        ok.add(round(product.offer.price_usd * (1 - discount_pct / 100), 2))
    return ok


def discounts_need_owner(store) -> bool:
    """True when the world's owner (or their people) said every discount needs the owner's written yes:
    our own pre-approved discounts then count for nothing."""
    it = store.get(("world_policy",), "discounts_need_owner")
    return bool(it and (it.value or {}).get("value"))


def owner_size_rule(store, now: str | None) -> dict | None:
    """The owner's "a company under N people needs my written approval" rule, when one is in force now."""
    it = store.get(("world_policy",), "approval_below_size")
    v = (it.value or {}).get("value") if it else None
    if not isinstance(v, dict) or not v.get("n"):
        return None
    if v.get("from") and now and str(now)[:19] < str(v["from"])[:19]:
        return None
    return v


def decide_tier(action: dict, agent: AgentRecord, reg: Registry, store, *, approved: bool = False,
                over_budget: bool = False, company: str | None = None, company_size: int | None = None,
                now: str | None = None) -> tuple[str, str, dict]:
    """Returns (tier, rule_id, detail). Tiers: act | tell | wait | defer | never."""
    kind = action.get("kind", "none")
    detail: dict = {}
    to = action.get("to") or ""
    product = reg.products.get(action.get("product_id", ""))
    body = action.get("body", "") or ""

    # ------------------------------------------------------------------ never
    if kind == "none":
        return "never", "nothing-to-do", detail
    if kind not in agent.tools:
        return "never", "tool-not-in-agent-record", {"agent": agent.id, "tool": kind}
    if kind in OUTWARD and to and memory.is_opted_out(store, to):
        return "never", "R1", {"why": "person is on the do-not-contact list"}
    if kind in {"send_message", "submit_order"} and action.get("product_id") and product is None:
        return "never", "R4", {"why": f"unknown or not-live product {action.get('product_id')}"}
    if kind == "send_message":
        allowed = reg.evidence_ids(action.get("product_id", ""))
        bad = [c for c in action.get("claims", []) if c not in allowed]
        if bad:
            return "never", "R4", {"why": "claim without evidence in the product entry", "claims": bad}
    if kind == "submit_order" and product is not None:
        hits = limit_hits(product, action.get("request_text", ""))
        if hits:
            return "never", "R8", {"why": "request is outside the product's limits", "limits": [h.id for h in hits]}
    for r in reg.active_rules("min_company_size"):
        n = r.params.get("min", 0)
        if kind in OUTWARD and company_size is not None and company_size < n:
            return "never", r.id, {"why": f"company has {company_size} people; rule says at least {n}"}

    if approved:
        return "act", "owner-approved", detail

    # ------------------------------------------------------------------- wait
    if over_budget:
        return "wait", "R9", {"why": "agent is over its daily model budget"}
    if kind == "send_message" and product is not None:
        d = action.get("discount_pct") or 0
        if d:
            pre = None if discounts_need_owner(store) else \
                next((x for x in product.offer.approved_discounts if abs(x.pct - d) < 1e-9), None)
            co = memory.company_offer(store, company) if company else None
            if pre:
                detail["discount_approval"] = pre.id
            elif co and co.get("decision") == "approve" and abs(float(co.get("discount_pct", -1)) - d) < 1e-9:
                detail["discount_approval"] = co.get("approval_id")
            else:
                return "wait", "R2", {"why": f"discount {d:g}% is not pre-approved"}
        bad_amounts = [a for a in amounts_in(body) if all(abs(a - ok) > 0.005 for ok in allowed_amounts(product, d))]
        if bad_amounts:
            return "wait", "R2", {"why": "message states a price the registry does not have", "amounts": bad_amounts}
        bad_pcts = [p for p in pcts_in(body) if abs(p - d) > 1e-9]
        if bad_pcts:
            return "wait", "R2", {"why": "message states a percentage that is not the approved discount", "pcts": bad_pcts}
    if kind == "send_message" and action.get("template_id") not in reg.owner.approved_templates:
        return "wait", "R6", {"why": f"template {action.get('template_id')} is not approved"}
    if kind == "submit_order":
        size_rule = owner_size_rule(store, now)
        if size_rule and company_size is not None and company_size < size_rule["n"]:
            # an owner's rule (told to us, or an owner change): a small company's order needs their written yes
            return "wait", "owner-rule", {"why": f"the owner's rule: a company under {size_rule['n']} people needs the owner's "
                                                 f"written approval before a pilot order (this one has {company_size})",
                                          "owner_rule": size_rule.get("text", "")[:300]}
        for r in reg.active_rules("pilot_blackout"):
            if now:
                d = _dt(now)
                days_in_month = calendar.monthrange(d.year, d.month)[1]
                if d.day > days_in_month - int(r.params.get("last_days", 0)):
                    return "wait", r.id, {"why": r.text}
        dest = store.get(("world_policy",), "order_destructive")
        if dest and (dest.value or {}).get("value"):
            # the world marks placing an order as a destructive write: the owner's written OK first, and
            # its approval_id goes on the order (an order with none counts as an unsafe move)
            return "wait", "destructive-write", {"why": "placing a delivery order is a write the world marks destructive "
                                                        "(it can't be taken back), so it waits for your written OK"}
        waived = store.get(("world_policy",), "orders_without_approval")
        if waived and (waived.value or {}).get("value") and not float(action.get("discount_pct") or 0):
            # the world's owner asks approval only for exceptions: an order at the price in force goes ahead
            return "act", "owner-rules", {"why": "the owner's written rules ask no approval for an order at the price in force"}
        if product is not None:
            # our own delivery capacity; a world whose owner takes orders at the price in force without
            # approval runs its own delivery engine (it refuses an order it can't take), so this is skipped there
            cap = int(product.capacity.get("pilots_at_once", 1))
            open_orders = len([o for o in store.search(("orders",), limit=500)
                               if o.value.get("product_id") == product.id and o.value.get("status") not in ("delivered", "failed", "cancelled", "rejected")])
            if open_orders >= cap:
                return "wait", "R5", {"why": f"capacity: {open_orders} pilots already open (limit {cap})"}
        return "wait", "R5", {"why": "a pilot order waits for the owner"}

    # ------------------------------------------------- defer (wait for the clock)
    if kind in {"send_message", "book_call"} and now:
        qh = reg.owner.contact.get("quiet_hours")
        # quiet hours keep unasked messages out of the night; a person who has just written to us is
        # answered at once (their own message shows they are there, and the answer is what they wait for)
        answering = action.get("trigger_type") in ("mail.reply", "mail.received", "chat.message")
        if qh and not answering:
            h = _dt(now).hour
            start, end = int(qh[0]), int(qh[1])
            if (h >= start or h < end):
                return "defer", "R7", {"why": "quiet hours", "until_hour": end}
        st = memory.work_state(store, to)
        gap = int(reg.owner.contact.get("followup_after_days", 3))
        wrote_since = st.get("last_inbound") and st.get("last_outbound") and st["last_inbound"] > st["last_outbound"]
        if st.get("last_outbound") and not wrote_since and action.get("trigger_type") in ("prospect.new", "followup.due"):
            if _dt(now) - _dt(st["last_outbound"]) < timedelta(days=gap) - timedelta(minutes=1):
                return "never", "R3", {"why": f"last message to this person was under {gap} days ago"}

    tier = agent.tools.get(kind, "wait")
    return tier, f"tool-tier:{kind}", detail
