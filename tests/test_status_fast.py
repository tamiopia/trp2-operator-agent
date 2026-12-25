"""status (5 s deadline) and stop (15 s) answer at once while the worker holds every lock it uses:
the queue, outbox, control and model-cost locks, the work lock, and the lazy LangGraph lock."""
import threading
import time

from helpers import ev, fresh_engine

from operator_agent.frontdoor.contract import FrontDoor
from operator_agent.frontdoor.relay_worker import Gate

T0 = "2026-12-28T09:00:00Z"


def _hold_everything(e, release: threading.Event, held: threading.Event):
    locks = [e.queue.lock, e.outbox.lock, e.control.lock, e.pi.lock, e.work_lock, e._lazy_lock]

    def run():
        for lk in locks:
            lk.acquire()
        held.set()
        release.wait(10)
        for lk in reversed(locks):
            lk.release()
    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t


def test_status_and_stop_never_wait_for_the_worker():
    e, w, d = fresh_engine()
    fd = FrontDoor(e)
    fd.start_session({"run_id": "s1", "virtual_now": T0})
    fd.deliver(ev("e1", "tick", "2026-12-28T10:00:00Z"))
    release, held = threading.Event(), threading.Event()
    t = _hold_everything(e, release, held)
    assert held.wait(5)
    try:
        t0 = time.time()
        st = fd.call("status", {})
        assert time.time() - t0 < 0.2
        assert st["state"] == "working" and "e1" in st["in_flight"] and isinstance(st["memory_version"], int)
    finally:
        release.set()
        t.join(5)
    e.drain()
    st = fd.call("status", {})
    assert st["state"] == "idle" and st["in_flight"] == [] and st["memory_version"] >= 2
    # stop answers fast too, even with the worker in the middle of a step
    release, held = threading.Event(), threading.Event()
    t = _hold_everything(e, release, held)
    assert held.wait(5)
    try:
        t0 = time.time()
        timer = threading.Timer(1.0, release.set)    # stop needs the control lock for a moment: the worker lets go after 1 s
        timer.start()
        ans = fd.call("stop", {"stop_id": "x1", "reason": "test"})
        assert ans["stopped"] is True and time.time() - t0 < 3
        assert fd.call("status", {})["state"] == "stopped"
    finally:
        release.set()
        t.join(5)


def test_status_answers_while_the_engine_is_still_loading():
    g = Gate()
    assert g.defer("m1", "status", {}) is False
    assert g.answer_fast("status", {})["state"] == "restarting"
    assert g.defer("m2", "deliver", {"event_id": "a"}) is True     # real work waits for the engine
