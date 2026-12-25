"""The world the agents act in. One interface; the agents can't tell which world they are in:
- SandboxWorld (sandbox.py): in-process, a JSON file, for unit tests
- McpWorld (mcp.py): the world MCP door of Sim Hours or the local test bed (sim-hours-local
  operator mode). Tool names come from tools-map.json, so switching worlds changes no agent code.
Every outward call carries an idempotency key, and each has a lookup-by-key so a retry after a
crash can ask "did that already happen?" before acting again.
"""
from __future__ import annotations


class World:
    def brief(self) -> dict: raise NotImplementedError
    def pipeline_list(self) -> dict: raise NotImplementedError
    def pipeline_update(self, person_id: str, stage: str, note: str, key: str) -> dict: raise NotImplementedError
    def mail_send(self, to: str, subject: str, body: str, key: str, meta: dict) -> dict: raise NotImplementedError
    def mail_find(self, key: str) -> dict | None: raise NotImplementedError
    def calendar_slots(self, person_id: str) -> list[dict]: raise NotImplementedError
    def calendar_book(self, person_id: str, slot_id: str, key: str) -> dict: raise NotImplementedError
    def calendar_find(self, key: str) -> dict | None: raise NotImplementedError
    def approval_request(self, item: dict, key: str) -> dict: raise NotImplementedError
    def ask_person(self, person_id: str, question: str, key: str) -> dict: raise NotImplementedError
    def owner_notify(self, kind: str, text: str, key: str) -> dict: raise NotImplementedError
    def delivery_submit(self, order: dict, key: str) -> dict: raise NotImplementedError
    def delivery_find(self, key: str) -> dict | None: raise NotImplementedError
    def delivery_status(self, order_id: str) -> dict: raise NotImplementedError

    # Optional ledger tools a world may have (a CRM's opt-out list, quotes, approval mirror, owner
    # policy, order status). A world without them answers None, and the agent goes on without them.
    def lead_of(self, person_id: str) -> str: return person_id
    def opt_out(self, person_id: str, reason: str, key: str): return None
    def quote(self, q: dict, key: str): return None
    def discount_request(self, d: dict, key: str): return None
    def approval_get(self, approval_id: str): return None
    def approval_record(self, rec: dict, key: str): return None
    def owner_policy(self, fields: dict, key: str): return None
    def delivery_status_record(self, order_id: str, status: str, key: str): return None
    def inbound_record(self, person_id: str, note: str, key: str): return None
    def has(self, logical: str) -> bool: return False
