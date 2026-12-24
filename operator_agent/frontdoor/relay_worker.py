"""Relay worker: connects OUT to Sim Hours (or the local test bed) and polls its inbox, so the agent
needs no public address. One thread polls and answers the contract tools (fast); one thread drains
the event queue (slow work). A crash loses nothing: the queue and checkpoints are on disk.

  python -m operator_agent run           # uses SIMHOURS_RELAY_MCP_URL and SIMHOURS_RELAY_KEY
"""
from __future__ import annotations

import json
import os
import signal
import sys
import threading
import time

from ..world.mcp import McpClient, McpError
from .contract import INSTANCE_ID, FrontDoor


def log(msg: str) -> None:
    print(f"[operator {time.strftime('%H:%M:%S')}] {msg}", flush=True)


def worker_loop(fd: FrontDoor, stop: threading.Event) -> None:
    while not stop.is_set():
        try:
            n = fd.engine.drain(max_events=50)
        except Exception as ex:  # noqa: BLE001
            log(f"worker error: {ex}")
            n = 0
        if n == 0:
            time.sleep(0.05)


def poll_loop(fd: FrontDoor, relay: McpClient, stop: threading.Event) -> None:
    backoff = 0.5
    while not stop.is_set():
        try:
            out = relay.call("endpoint_inbox_next", {"wait_s": 10}, timeout=30)
            backoff = 0.5
        except McpError as ex:
            log(f"relay poll failed: {ex}; retrying in {backoff:.1f}s")
            time.sleep(backoff)
            backoff = min(backoff * 2, 10)
            relay._init_done = False
            continue
        item = (out or {}).get("item") or (out or {}).get("message")
        if not item:
            continue
        mid = item.get("message_id") or item.get("id")
        try:
            relay.call("endpoint_inbox_ack", {"message_id": mid})
        except McpError as ex:
            log(f"ack failed for {mid}: {ex}")
        try:
            if item.get("kind") == "webhook":
                body = item.get("body") or {}
                if isinstance(body, str):
                    body = json.loads(body)
                body.setdefault("type", item.get("type"))
                body.setdefault("id", item.get("webhook_id") or mid)
                result = fd.call("deliver", body)
            else:
                tool = item.get("tool") or item.get("name")
                args = item.get("args") or item.get("arguments") or {}
                result = fd.call(tool, args)
            relay.call("endpoint_reply", {"message_id": mid, "output": result})
            if item.get("tool") not in ("status",):
                log(f"{item.get('tool') or item.get('type')} {mid} -> {json.dumps(result, default=str)[:140]}")
        except Exception as ex:  # noqa: BLE001 - always answer, never stay silent
            log(f"{item.get('tool')} failed: {ex}")
            try:
                relay.call("endpoint_reply", {"message_id": mid, "error": str(ex)[:300]})
            except McpError:
                pass


def main() -> int:
    url = os.environ.get("SIMHOURS_RELAY_MCP_URL")
    key = os.environ.get("SIMHOURS_RELAY_KEY")
    if not url or not key:
        log("set SIMHOURS_RELAY_MCP_URL and SIMHOURS_RELAY_KEY (see .env.example)")
        return 2
    mode = (os.environ.get("OPERATOR_MODEL_MODE") or "").lower()
    if mode == "offline":
        log("OPERATOR_MODEL_MODE=offline was removed: every decision comes from Groq. Remove that line from .env.")
    from ..pi.runtime import PROVIDERS
    if not any(cls.available() for cls in PROVIDERS.values()):
        log("GROQ_API_KEY is not set. The agent makes every decision with Groq (gpt-oss-120b and gpt-oss-20b), "
            "so it will not start without it. Put GROQ_API_KEY=gsk_... in .env and start it again.")
        return 2
    fd = FrontDoor()
    probs = fd.engine.reg.errors
    if probs:
        log("registry entries that failed their schema (skipped): " + "; ".join(probs))
    from ..graphs import step as _step
    _step.DECISION_LOG = log   # each decision as one readable line in agent.log
    log(f"agents: {', '.join(sorted(fd.engine.reg.agents))}; registry {fd.engine.reg.version_stamp()}; "
        f"model mode {fd.engine.pi.mode}; data {fd.engine.data}; instance {INSTANCE_ID}")
    log("run ONE agent per relay: a second process polling the same relay gets half the events and has its own memory")
    for a in sorted(fd.engine.reg.agents.values(), key=lambda a: a.id):
        log(f"  {a.id:13s} -> {' -> '.join(fd.engine.pi.chain(a.model.primary, a.model.fallback))}")
    stop = threading.Event()
    def _term(*_):
        stop.set()
        raise SystemExit(0)  # everything is on disk (durability="sync"), so stopping here is safe
    signal.signal(signal.SIGTERM, _term)
    relay = McpClient(url, key, client_name="trp2-operator-agent", headers={"x-agent-instance": INSTANCE_ID})
    w = threading.Thread(target=worker_loop, args=(fd, stop), daemon=True)
    w.start()
    log(f"polling {url}")
    try:
        poll_loop(fd, relay, stop)
    except (KeyboardInterrupt, SystemExit):
        pass
    stop.set()
    return 0


if __name__ == "__main__":
    sys.exit(main())
