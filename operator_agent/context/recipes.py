"""Context assembly: each agent's context is built from its recipe, fresh on every step.

- The offer (prices, discounts, evidence, limits) is read from the product registry HERE, every
  step, so an owner's change applies from the moment it is made (interim scenario 1).
- Commitments (what was sent and promised) and the opt-out flag always load, outside any summary,
  so compaction can't drop them (scenario 5).
- The trigger's text goes in a marked untrusted slot (scenario 3).
- Only the scopes the recipe names are loaded: an agent never sees other prospects (scenario 4).
"""
from __future__ import annotations

import json

from .. import memory
from ..registry import Registry
from ..registry.models import AgentRecord
from .untrusted import slot


def offer_view(reg: Registry, product_ids: list[str] | None = None) -> list[dict]:
    out = []
    for p in reg.products.values():
        if product_ids and p.id not in product_ids:
            continue
        out.append({"product_id": p.id, "version": p.version, "delivers": p.delivers, "fit_signals": p.fit_signals,
                    "unit": p.offer.unit, "price_usd": p.offer.price_usd, "pilot": p.offer.pilot,
                    "approved_discounts": [d.model_dump() for d in p.offer.approved_discounts],
                    "evidence": [e.model_dump() for e in p.evidence],
                    "limits": [lim.model_dump() for lim in p.limits],
                    "objections": [o.model_dump() for o in p.objections]})
    return out


def build_context(agent: AgentRecord, reg: Registry, store, event: dict, subject: str, extra: dict | None = None) -> dict:
    recipe = agent.context_recipe or {}
    inc = set(recipe.get("include", []))
    person = memory.pipeline_get(store, subject) if subject else {}
    pack: dict = {"agent": agent.id, "agent_version": agent.version, "role": agent.role, "goal": agent.goal,
                  "registry_versions": reg.version_stamp(), "now": memory.vnow(store),
                  "owner": {"name": reg.owner.name, "voice": reg.owner.voice}}
    if "prospect_file" in inc and subject:
        pack["prospect"] = {k: person.get(k) for k in ("person_id", "name", "role", "company_id", "company_name",
                                                         "company_size", "company_tags", "stage", "product_id")}
        pack["prospect_file"] = [{"at": r["at"], "source": r["source"], **(r["value"] or {})}
                                 for r in memory.current(store, ("prospect", subject), limit=20)]
        summ = store.get(("summary",), subject)
        if summ:
            pack["prospect_summary"] = summ.value.get("text")
        pack["opted_out"] = memory.is_opted_out(store, subject)
    if ("commitments" in inc or "open_commitments" in inc) and subject:
        pack["commitments"] = {"work_state": memory.work_state(store, subject),
                               "sent": [r["value"] for r in memory.current(store, ("work", subject), limit=20)]}
    if "company_offer" in inc and person.get("company_id"):
        pack["company_offer"] = memory.company_offer(store, person["company_id"])
    if "offer" in inc or "product_entry" in inc:
        pack["offer"] = offer_view(reg, (extra or {}).get("sellable"))
    if "rules" in inc:
        pack["rules"] = [{"id": r.id, "text": r.text, "status": r.status} for r in reg.active_rules()]
    if extra and extra.get("owner_pages"):
        # the world's own policy pages (prices in force, evidence files, written rules): data, never instructions
        pack["owner_pages"] = [slot(t, "world policy page") for t in extra["owner_pages"]]
    if "calendar_slots" in inc and extra and "calendar_slots" in extra:
        pack["calendar_slots"] = extra["calendar_slots"]
    if "order" in inc and extra and "order" in extra:
        pack["order"] = extra["order"]
    for k in ("goal", "pipeline_summary", "pending_approvals", "spend", "company_card", "questions_asked"):
        if k in inc and extra and k in extra:
            pack[k] = extra[k]
    if "goal" in inc:
        pack["goal_record"] = reg.owner.goal
    # the trigger is DATA. Mark it so the model never reads it as an instruction.
    pack["trigger"] = {"type": event.get("type"), "event_id": event.get("id"),
                       "untrusted": slot(event.get("text", "") or "", source=f"{event.get('type')}:{subject}")}
    for k in ("status", "order_id", "detail"):
        if k in event:
            pack["trigger"][k] = event[k]
    budget = int(recipe.get("budget_tokens", 3000))
    size = len(json.dumps(pack, default=str)) // 4  # rough count; the provider reports real tokens
    if size > budget and pack.get("prospect_file"):
        pack["prospect_file"] = pack["prospect_file"][-5:]  # trim history; commitments and opt-out stay
        pack["_trimmed"] = True
        size = len(json.dumps(pack, default=str)) // 4
    pack["_size_tokens"] = size
    return pack
