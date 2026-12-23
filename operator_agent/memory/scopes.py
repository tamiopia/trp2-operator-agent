"""Long-term memory in the LangGraph SqliteStore (data/operator.db), in three scopes plus control.

Scopes (namespaces are tuples):
  ("prospect", <person>)   what a person said, asked, wants; facts about them, with source   [prospect]
  ("company", <company>)   the company card and its ONE offer decision (discounts)            [prospect]
  ("work", <person>)       what was sent, what is promised, follow-up state (commitments)    [work]
  ("business",)            facts about the business and its rules, with source               [business]
  ("dnc",)                 do-not-contact: one key per person; checked by policy first (R1)
  ("events",)              event ids already taken in (dedupe)
  ("approvals",)           approval id -> thread id, the item, the decision
  ("pending", <thread>)    events that arrived while a thread waited for the owner
  ("pipeline",)            one row per person: stage, company, last outbound/inbound times
  ("control",)             kill switch, session, virtual clock

Every remembered entry is {value, source, at, replaced_by, forgotten}. Nothing is overwritten in
place: a correction is a new entry and the old one points at it (replaced_by). Prices are never
stored here: they are read from the product registry each step.
"""
from __future__ import annotations

import uuid

__all__ = ["remember", "forget", "current", "is_opted_out", "opt_out", "seen_event", "vnow",
           "set_vnow", "pipeline_get", "pipeline_put", "pipeline_all", "work_state", "set_work_state",
           "company_offer", "set_company_offer"]


def vnow(store) -> str:
    it = store.get(("control",), "clock")
    return it.value["now"] if it else "1970-01-01T00:00:00Z"


def set_vnow(store, iso: str | None) -> None:
    if iso and iso > vnow(store):
        store.put(("control",), "clock", {"now": iso})


def remember(store, scope: tuple, value: dict, source: str, replaces: str | None = None, key: str | None = None) -> str:
    key = key or str(uuid.uuid4())
    store.put(scope, key, {"value": value, "source": source, "at": vnow(store), "replaced_by": None, "forgotten": False})
    if replaces:
        old = store.get(scope, replaces)
        if old:
            v = dict(old.value)
            v["replaced_by"] = key
            store.put(scope, replaces, v)
    return key


def forget(store, scope: tuple, key: str, reason: str) -> None:
    item = store.get(scope, key)
    if item:
        store.put(scope, key, {"value": None, "source": item.value.get("source"), "at": vnow(store),
                               "replaced_by": None, "forgotten": True, "forget_reason": reason})


def current(store, scope: tuple, limit: int = 50) -> list[dict]:
    items = store.search(scope, limit=500)
    rows = [i.value | {"key": i.key} for i in items
            if isinstance(i.value, dict) and "value" in i.value and not i.value.get("forgotten") and not i.value.get("replaced_by")]
    rows.sort(key=lambda r: (r.get("at") or "", r["key"]))
    return rows[-limit:]


def is_opted_out(store, person: str) -> bool:
    return store.get(("dnc",), person) is not None


def opt_out(store, person: str, source: str) -> None:
    if not is_opted_out(store, person):
        store.put(("dnc",), person, {"source": source, "at": vnow(store)})


def seen_event(store, event_id: str) -> bool:
    """True if this event id was already taken in. Events can arrive twice."""
    if store.get(("events",), event_id) is not None:
        return True
    store.put(("events",), event_id, {"at": vnow(store)})
    return False


def pipeline_get(store, person: str) -> dict:
    it = store.get(("pipeline",), person)
    return dict(it.value) if it else {}


def pipeline_put(store, person: str, **fields) -> dict:
    row = pipeline_get(store, person)
    row.update(fields)
    row.setdefault("person_id", person)
    store.put(("pipeline",), person, row)
    return row


def pipeline_all(store) -> list[dict]:
    return [i.value for i in store.search(("pipeline",), limit=1000)]


def work_state(store, person: str) -> dict:
    it = store.get(("work_state",), person)
    return dict(it.value) if it else {"followups_sent": 0, "last_outbound": None, "last_inbound": None,
                                       "awaiting_reply": False, "followup_on": None, "promises": []}


def set_work_state(store, person: str, **fields) -> dict:
    st = work_state(store, person)
    st.update(fields)
    store.put(("work_state",), person, st)
    return st


def company_offer(store, company: str) -> dict | None:
    it = store.get(("company", company), "offer")
    return dict(it.value) if it else None


def set_company_offer(store, company: str, offer: dict) -> None:
    store.put(("company", company), "offer", offer)


