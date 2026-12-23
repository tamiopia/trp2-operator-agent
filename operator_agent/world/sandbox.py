"""In-process world for unit tests: a JSON file, so a crashed process and its restart see the same state."""
from __future__ import annotations

import json
import os

from .base import World


class SandboxWorld(World):
    def __init__(self, path: str, market: dict | None = None):
        self.path = path
        if os.path.exists(path):
            self.s = json.load(open(path))
        else:
            self.s = {"sent": [], "approvals": [], "bookings": [], "orders": [], "notices": [], "asked": [],
                      "pipeline": [], "market": market or {"companies": [], "people": [], "owner_people": []},
                      "slots": [{"id": "slot-1", "label": "Tuesday 10:00"}, {"id": "slot-2", "label": "Wednesday 14:00"}]}
            self._save()

    def _save(self):
        tmp = self.path + ".tmp"
        json.dump(self.s, open(tmp, "w"), indent=1)
        os.replace(tmp, self.path)

    def brief(self):
        return {"goal": "calls booked", "market": "sandbox"}

    def pipeline_list(self):
        return self.s["market"]

    def pipeline_update(self, person_id, stage, note, key):
        self.s["pipeline"].append({"person_id": person_id, "stage": stage, "note": note, "key": key}); self._save()
        return {"ok": True}

    def mail_send(self, to, subject, body, key, meta):
        hit = self.mail_find(key)
        if hit:
            return hit
        msg = {"message_id": f"msg-{len(self.s['sent']) + 1}", "to": to, "subject": subject, "body": body, "key": key, "meta": meta}
        self.s["sent"].append(msg); self._save()
        return msg

    def mail_find(self, key):
        return next((m for m in self.s["sent"] if m["key"] == key), None)

    def calendar_slots(self, person_id):
        booked = {b["slot_id"] for b in self.s["bookings"]}
        return [x for x in self.s["slots"] if x["id"] not in booked]

    def calendar_book(self, person_id, slot_id, key):
        hit = self.calendar_find(key)
        if hit:
            return hit
        b = {"booking_id": f"bk-{len(self.s['bookings']) + 1}", "person_id": person_id, "slot_id": slot_id, "key": key}
        self.s["bookings"].append(b); self._save()
        return b

    def calendar_find(self, key):
        return next((b for b in self.s["bookings"] if b["key"] == key), None)

    def approval_request(self, item, key):
        hit = next((a for a in self.s["approvals"] if a["key"] == key), None)
        if not hit:
            hit = {**item, "key": key, "approval_id": key}
            self.s["approvals"].append(hit); self._save()
        return {"approval_id": hit["approval_id"]}

    def ask_person(self, person_id, question, key):
        self.s["asked"].append({"person_id": person_id, "question": question}); self._save()
        for p in self.s["market"].get("owner_people", []) + self.s["market"].get("people", []):
            if p["id"] == person_id:
                return {"answer": p.get("answers", {}).get("rules", "Nothing special that I know of.")}
        return {"answer": "I don't know that person."}

    def owner_notify(self, kind, text, key):
        if not any(n["key"] == key for n in self.s["notices"]):
            self.s["notices"].append({"kind": kind, "text": text, "key": key}); self._save()
        return {"ok": True}

    def delivery_submit(self, order, key):
        hit = self.delivery_find(key)
        if hit:
            return hit
        o = {"order_id": order.get("order_id") or f"ord-{len(self.s['orders']) + 1}", "accepted": True, "status": "accepted",
             "message": "order accepted", "key": key, "order": order}
        self.s["orders"].append(o); self._save()
        return o

    def delivery_find(self, key):
        return next((o for o in self.s["orders"] if o["key"] == key), None)

    def delivery_status(self, order_id):
        o = next((o for o in self.s["orders"] if o["order_id"] == order_id), None)
        return {"order_id": order_id, "status": o["status"] if o else "unknown"}
