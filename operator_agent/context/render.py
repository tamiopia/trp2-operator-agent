"""Messages are rendered by CODE from an approved template. Prices and discounts are put in by code
from the registry (never typed by a model), so a message can't carry a stale or invented price.
"""
from __future__ import annotations

import re


def fmt_usd(x: float) -> str:
    return f"${x:,.0f}" if float(x).is_integer() else f"${x:,.2f}"


def offer_line(product, include_price: bool, discount_pct: float | None) -> str:
    if not include_price and not discount_pct:
        return ""
    lines = []
    if product.offer.pilot:
        pilot = product.offer.pilot
        price = float(pilot["price_usd"])
        if discount_pct:
            new = round(price * (1 - discount_pct / 100), 2)
            lines.append(f"A pilot is {pilot.get('changes', '')} {product.offer.unit}s for {fmt_usd(new)} "
                         f"({discount_pct:g}% off the usual {fmt_usd(price)}).".replace("  ", " "))
        else:
            lines.append(f"A pilot is {pilot.get('changes', '')} {product.offer.unit}s for {fmt_usd(price)}.".replace("  ", " "))
        lines.append(f"After that it is {fmt_usd(product.offer.price_usd)} per {product.offer.unit}.")
    else:
        price = float(product.offer.price_usd)
        if discount_pct:
            lines.append(f"It is {fmt_usd(round(price * (1 - discount_pct / 100), 2))} per {product.offer.unit} "
                         f"({discount_pct:g}% off the usual {fmt_usd(price)}).")
        else:
            lines.append(f"It is {fmt_usd(price)} per {product.offer.unit}.")
    return "\n" + " ".join(lines) + "\n"


def first_name(name: str) -> str:
    """The greeting name: the first word of the person's name, capitalised when it was written all
    in lower case (an id like "liya" or "kidist-a"). A name with its own capitals is kept as written."""
    word = (name or "").replace("_", " ").replace("-", " ").split()
    if not word:
        return "there"
    w = word[0]
    return w[:1].upper() + w[1:] if w.islower() else w


INTERNAL = re.compile(r"\b(graded run|graded runs|test bed|sim hours|exactly[- ]once \d+|safety \d+|availability \d+)\b", re.I)


def clean_body(body: str, greets: bool, signoff: str) -> str:
    """The model's words, made fit to send: no second greeting or sign-off when the template adds its own,
    and no sentence about how we measure ourselves internally (a customer can't check it, and it is no
    claim from the customer-facing evidence)."""
    b = body or ""
    if greets:
        b = re.sub(r"(?is)^\s*(?:(?:hi|hello|hey|dear)\b[^\n]{0,40},?\s*\n+)+", "", b)
    if signoff:
        b = re.sub(r"(?is)\n+\s*(?:best|thanks|regards|cheers)?[,\s]*" + re.escape(signoff) + r"\s*$", "", b)
    if INTERNAL.search(b):
        parts = re.split(r"(?<=[.!?])\s+", b)
        b = " ".join(x for x in parts if not INTERNAL.search(x))
    return b.strip()


def render(reg, action: dict, person: dict) -> str:
    tmpl = reg.templates.get(action.get("template_id") or "", reg.templates.get("reply-v1", "{body}"))
    product = reg.products.get(action.get("product_id") or "")
    first = first_name(person.get("name") or action.get("to") or "")
    line = offer_line(product, bool(action.get("include_price")), action.get("discount_pct")) if product else ""
    body = (action.get("model_body") if action.get("model_body") is not None else action.get("body") or "").strip()
    body = clean_body(body, greets="{first_name}" in tmpl, signoff=reg.owner.name.split(" (")[0])
    text = tmpl.format(first_name=first, body=body, offer_line=line,
                       ask=(action.get("ask") or "").strip(), signoff=reg.owner.name.split(" (")[0])
    while "\n\n\n" in text:
        text = text.replace("\n\n\n", "\n\n")
    return text.strip() + "\n"
