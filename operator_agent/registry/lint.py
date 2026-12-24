"""Registry linter: `python -m operator_agent lint`. Catches a bad entry before an agent reads it."""
from __future__ import annotations

import os
import re
from pathlib import Path

from .loader import Registry

PRICE_RE = re.compile(r"\$\s?\d|\b\d+(\.\d+)?\s?(usd|dollars)\b|\b\d+\s?%", re.I)


def lint(reg: Registry) -> list[str]:
    problems = list(reg.errors)
    ids = set()
    for r in reg.owner.rules:
        if r.id in ids:
            problems.append(f"owner: duplicate rule id {r.id}")
        ids.add(r.id)
    if len(reg.owner.rules) < 10:
        problems.append(f"owner: only {len(reg.owner.rules)} rules; the brief asks for at least 10")
    for t in reg.owner.approved_templates:
        if t not in reg.templates:
            problems.append(f"owner: approved template {t} has no file in templates/")
    ev_root = os.environ.get("EVIDENCE_ROOT")
    for p in reg.all_products.values():
        ev = {e.id for e in p.evidence}
        if not p.evidence:
            problems.append(f"product {p.id}: no evidence; it can claim nothing")
        for e in p.evidence:
            if not e.file:
                problems.append(f"product {p.id}: evidence {e.id} has no file")
            elif ev_root and not (Path(ev_root) / e.file.split("#")[0]).exists():
                problems.append(f"product {p.id}: evidence file missing: {e.file} (EVIDENCE_ROOT={ev_root})")
        for o in p.objections:
            if o.evidence and o.evidence not in ev:
                problems.append(f"product {p.id}: objection cites unknown evidence {o.evidence}")
            if PRICE_RE.search(o.a):
                problems.append(f"product {p.id}: an objection answer states a price; prices live only in offer")
        if p.delivery_channel.get("kind") == "factory-contract-v1" and not p.harness_version:
            problems.append(f"product {p.id}: factory channel without harness_version")
    for a in reg.agents.values():
        if not a.triggers:
            problems.append(f"agent {a.id}: no triggers")
        if PRICE_RE.search(a.instructions or ""):
            problems.append(f"agent {a.id}: instructions mention a price; prices live only in products/")
        from ..pi.catalog import PRICES
        from ..pi.runtime import PROVIDERS
        for spec in [a.model.primary, *a.model.fallback]:
            if ":" not in spec:
                problems.append(f"agent {a.id}: model '{spec}' must be provider:model")
            elif spec.split(":", 1)[0] not in PROVIDERS:
                problems.append(f"agent {a.id}: unknown provider in '{spec}' (known: {', '.join(PROVIDERS)})")
            elif spec not in PRICES:
                problems.append(f"agent {a.id}: '{spec}' is not in pi/catalog.py (use a Groq production model)")
    return problems
