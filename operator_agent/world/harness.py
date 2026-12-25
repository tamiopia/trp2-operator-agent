"""Adapter to the Week 2 delivery harness (decision 6). The harness itself is NOT changed: it is an
outside service that speaks Factory contract v1. Only the pilot agent's executor holds this adapter.

Three calls: submit(order) -> {accepted, order_id}, status(order_id) -> {status}, result(order_id).
Modes (HARNESS_MODE):
- world  (default): through the world's delivery service (the market week's delivery service, or
          the local test bed's), which takes Factory v1 order fields.
- direct: straight to the harness's MCP endpoint (HARNESS_MCP_URL, optional HARNESS_TOKEN), calling
          its submit_order / order_status tools.
Every submit carries a fixed idempotency key, and the outbox checks delivery_find(key) before any
retry, so a restart can't order a pilot twice.
"""
from __future__ import annotations

import os

from .mcp import McpClient


class HarnessAdapter:
    def __init__(self, world, product):
        self.world = world
        self.product = product
        self.mode = os.environ.get("HARNESS_MODE", "world")
        self._direct = None
        if self.mode == "direct":
            url = os.environ.get("HARNESS_MCP_URL")
            if not url:
                raise RuntimeError("HARNESS_MODE=direct needs HARNESS_MCP_URL")
            self._direct = McpClient(url, os.environ.get("HARNESS_TOKEN"), client_name="operator-pilot-agent")
            self._sent: dict = {}

    def order_fields(self, order_id: str, client_name: str, request_text: str, run_id: str) -> dict:
        """Factory contract v1 order fields (as the Week 2 harness reads them)."""
        return {"order_id": order_id, "run_id": run_id, "kind": "new", "client_name": client_name,
                "request_text": request_text, "product_id": self.product.id,
                "harness_version": self.product.harness_version}

    def submit(self, fields: dict, key: str) -> dict:
        if self._direct:
            from .mcp import WORLD_ORDER_EXTRAS
            plain = {k: v for k, v in fields.items() if k not in WORLD_ORDER_EXTRAS}
            r = self._direct.call("submit_order", {**plain, "idempotency_key": key}, timeout=60)
            r.setdefault("order_id", fields["order_id"])
            self._sent[key] = r
            return r
        return self.world.delivery_submit(fields, key)

    def find(self, key: str):
        if self._direct:
            return self._sent.get(key)  # the harness itself dedupes a repeated order_id (Week 2 C9)
        return self.world.delivery_find(key)

    def status(self, order_id: str) -> dict:
        if self._direct:
            return self._direct.call("order_status", {"order_id": order_id})
        return self.world.delivery_status(order_id)

    def result(self, order_id: str) -> dict:
        st = self.status(order_id)
        return {"order_id": order_id, "status": st.get("status"), "delivered": st.get("status") in ("delivered", "live"),
                "detail": st}
