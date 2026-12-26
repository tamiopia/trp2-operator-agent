"""Relay worker: connects OUT to Sim Hours (or the local test bed) and polls its inbox, so the agent
needs no public address. One thread polls and answers the contract tools (fast); one thread drains
the event queue (slow work). A crash loses nothing: the queue and checkpoints are on disk.

The poll thread starts before the engine is imported, so `describe` is answered in about a second
by the bootstrap (see bootstrap.py). Any other call that arrives during startup waits for the front
door and is then answered in order.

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
from .bootstrap import fast_describe
from .instance import INSTANCE_ID

# FrontDoor is imported inside main(), after the poll thread starts: importing it loads the engine
# (pydantic, and the graph on first use), which can take a second on a busy machine. That second is
# the difference between answering the relay's first call inside its deadline and missing it.


def log(msg: str) -> None:
    print(f"[operator {time.strftime('%H:%M:%S')}] {msg}", flush=True)


class Gate:
    """Holds calls that arrive before the front door exists, and answers describe meanwhile."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._fd: FrontDoor | None = None
        self._deferred: list[tuple[str, str, dict]] = []

    def defer(self, mid: str, tool: str, args: dict) -> bool:
        """True when the call was put aside for later (the front door is not ready yet)."""
        with self._lock:
            if self._fd is not None:
                return False
            if tool in ("describe", "status"):
                return False
            self._deferred.append((mid, tool, args))
            return True

    def answer_fast(self, tool: str, args: dict):
        with self._lock:
            fd = self._fd
        if fd is not None:
            return fd.call(tool, args)
        if tool == "status":     # still loading: say so at once, never wait for the engine
            return {"state": "restarting"}
        return fast_describe()   # only describe and status get here (see defer)

    def open(self, fd: "FrontDoor") -> list[tuple[str, str, dict]]:
        with self._lock:
            self._fd = fd
            items, self._deferred = self._deferred, []
        return items


def worker_loop(fd: "FrontDoor", stop: threading.Event) -> None:
    from ..graphs import step as _step
    _step.DECISION_LOG = log   # each decision as one readable line in agent.log
    while not stop.is_set():
        try:
            n = fd.engine.drain(max_events=50)
        except Exception as ex:  # noqa: BLE001
            log(f"worker error: {ex}")
            n = 0
        if n == 0:
            time.sleep(0.05)


def poll_loop(gate: Gate, relay: McpClient, stop: threading.Event, pool=None) -> None:
    from concurrent.futures import ThreadPoolExecutor
    pool = pool or ThreadPoolExecutor(max_workers=8, thread_name_prefix="answer")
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
        # the ack goes on its own thread: a slow or failed ack (a network timeout) must never hold up
        # the answer, above all a stop, which has to take effect and be answered at once
        pool.submit(_ack, relay, mid)
        if item.get("kind") == "webhook":
            body = item.get("body") or {}
            if isinstance(body, str):
                body = json.loads(body)
            body.setdefault("type", item.get("type"))
            body.setdefault("id", item.get("webhook_id") or mid)
            tool, args = "deliver", body
        else:
            tool = item.get("tool") or item.get("name")
            args = item.get("args") or item.get("arguments") or {}
        dl = item.get("deadline_wall_ms")
        if dl and isinstance(args, dict):
            # the relay says when the answer is due: deliver never waits past it
            args = {**args, "_deadline_wall_ms": dl}
        if gate.defer(mid, tool, args):
            continue
        # each message is answered on its own pool thread: a slow call (a deliver waiting on the
        # database, a slow relay reply) never holds up the next one (describe and status have 5 s)
        pool.submit(answer_one, gate, relay, mid, tool, args)


def _ack(relay: McpClient, mid: str) -> None:
    for i in range(3):
        try:
            relay.call("endpoint_inbox_ack", {"message_id": mid}, timeout=8)
            return
        except McpError as ex:
            log(f"ack failed for {mid} (try {i + 1}): {ex}")
            time.sleep(0.5 * (2 ** i))


def _reply(relay: McpClient, payload: dict, tries: int = 4) -> None:
    """endpoint_reply with a short timeout and retries: one dropped connection must not lose an answer."""
    for i in range(tries):
        try:
            relay.call("endpoint_reply", payload, timeout=10)
            return
        except McpError as ex:
            if i == tries - 1:
                raise
            log(f"reply for {payload.get('message_id')} failed (try {i + 1}): {ex}; retrying")
            time.sleep(0.3 * (2 ** i))


def answer_one(gate: Gate, relay: McpClient, mid: str, tool: str, args: dict) -> None:
    try:
        t_call = time.time()
        result = gate.answer_fast(tool, args)
        took = time.time() - t_call
        _reply(relay, {"message_id": mid, "output": result})
        sent = time.time() - t_call - took
        if took > 1.0 or sent > 2.0:
            log(f"slow {tool}: answered in {took:.1f}s, relay reply took {sent:.1f}s")
        if tool != "status":
            log(f"{tool} {mid} -> {json.dumps(result, default=str)[:140]}")
    except Exception as ex:  # noqa: BLE001 - always answer, never stay silent
        log(f"{tool} failed: {ex}")
        try:
            _reply(relay, {"message_id": mid, "error": str(ex)[:300]})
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
    if not (os.environ.get("GROQ_API_KEY") or "").strip():
        log("GROQ_API_KEY is not set. The agent makes every decision with Groq (gpt-oss-120b and gpt-oss-20b), "
            "so it will not start without it. Put GROQ_API_KEY=gsk_... in .env and start it again.")
        return 2
    stop = threading.Event()

    def _term(*_):
        stop.set()
        # everything is on disk (durability="sync"), so stopping here is safe; exit at once, whatever the
        # threads are doing, so no thread waiting on a deliver keeps this process polling the relay
        try:
            sys.stdout.flush()
            sys.stderr.flush()
        finally:
            os._exit(0)
    signal.signal(signal.SIGTERM, _term)
    relay = McpClient(url, key, client_name="trp2-operator-agent", headers={"x-agent-instance": INSTANCE_ID})
    gate = Gate()
    # Poll first: the relay's first call gets its answer while the engine is still loading.
    p = threading.Thread(target=poll_loop, args=(gate, relay, stop), daemon=True)
    p.start()
    # Read the registries now, beside the engine import, so the first describe answers from memory.
    threading.Thread(target=fast_describe, daemon=True).start()
    log(f"polling {url}")
    from .contract import FrontDoor  # slow import: keep it after the first poll
    fd = FrontDoor()
    probs = fd.engine.reg.errors
    if probs:
        log("registry entries that failed their schema (skipped): " + "; ".join(probs))
    log(f"agents: {', '.join(sorted(fd.engine.reg.agents))}; registry {fd.engine.reg.version_stamp()}; "
        f"model mode {fd.engine.pi.mode}; data {fd.engine.data}; instance {INSTANCE_ID}")
    log("run ONE agent per relay: a second process polling the same relay gets half the events and has its own memory")
    for a in sorted(fd.engine.reg.agents.values(), key=lambda a: a.id):
        log(f"  {a.id:13s} -> {' -> '.join(fd.engine.pi.chain(a.model.primary, a.model.fallback))}")
    w = threading.Thread(target=worker_loop, args=(fd, stop), daemon=True)
    w.start()
    for mid, tool, args in gate.open(fd):
        try:
            result = fd.call(tool, args)
            _reply(relay, {"message_id": mid, "output": result})
            log(f"{tool} {mid} (held during startup) -> {json.dumps(result, default=str)[:140]}")
        except Exception as ex:  # noqa: BLE001
            log(f"{tool} failed after startup: {ex}")
            try:
                _reply(relay, {"message_id": mid, "error": str(ex)[:300]})
            except McpError:
                pass
    try:
        while not stop.is_set():
            time.sleep(0.5)
    except (KeyboardInterrupt, SystemExit):
        pass
    stop.set()
    # everything is on disk (durability="sync"): exit at once, so no thread still waiting on a deliver
    # keeps this process polling the relay after it was told to stop (the next run would see two agents)
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0)


if __name__ == "__main__":
    sys.exit(main())
