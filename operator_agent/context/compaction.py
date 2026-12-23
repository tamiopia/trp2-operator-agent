"""Compaction: long prospect files are summarised to keep context small.

What compaction may touch: the prospect's free-text history (scope ("prospect", id)).
What it never touches: the do-not-contact list, commitments in ("work", id) and work_state,
the company offer, approvals, and the registries. Those live outside the summary by design,
so an opt-out or a promise survives any number of compactions (interim scenario 5).
"""
from __future__ import annotations

from .. import memory


def compact(store, person: str, keep_last: int = 3) -> dict:
    rows = memory.current(store, ("prospect", person), limit=500)
    if len(rows) <= keep_last:
        return {"compacted": 0}
    old = rows[:-keep_last]
    lines = []
    for r in old:
        v = r.get("value") or {}
        lines.append(f"{r['at'][:10]} {v.get('kind', 'note')}: {str(v.get('text') or v.get('fact') or '')[:80]}")
    prev = store.get(("summary",), person)
    text = ((prev.value["text"] + "\n") if prev else "") + "\n".join(lines)
    store.put(("summary",), person, {"text": text[-2000:], "at": memory.vnow(store)})
    for r in old:
        memory.forget(store, ("prospect", person), r["key"], reason="compacted into summary")
    return {"compacted": len(old)}
