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
        assert st["state"] == "working"
        assert "e1" in e.status_fast()["in_flight"]
    finally:
        release.set()
        t.join(5)
    e.drain()
    st = fd.call("status", {})
    assert st["state"] == "idle" and e.status_fast()["in_flight"] == [] and e.status_fast()["memory_version"] >= 2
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


def test_a_slow_call_does_not_hold_up_the_next_one():
    """Relay messages are answered on a pool: a deliver stuck for seconds doesn't delay describe."""
    from concurrent.futures import ThreadPoolExecutor
    from operator_agent.frontdoor import relay_worker as rw

    e, w, d = fresh_engine()
    fd = FrontDoor(e)
    g = Gate()
    g.open(fd)
    replies = {}

    class Relay:
        def call(self, name, args, timeout=None):
            replies[args["message_id"]] = (time.time(), args.get("output"))
            return {}
    release, held = threading.Event(), threading.Event()
    t = _hold_everything(e, release, held)     # deliver will wait for the control lock
    assert held.wait(5)
    pool = ThreadPoolExecutor(max_workers=4)
    t0 = time.time()
    pool.submit(rw.answer_one, g, Relay(), "m1", "deliver", {"event_id": "x", "kind": "tick"})
    pool.submit(rw.answer_one, g, Relay(), "m2", "describe", {})
    pool.submit(rw.answer_one, g, Relay(), "m3", "status", {})
    deadline = time.time() + 3
    while time.time() < deadline and not ("m2" in replies and "m3" in replies):
        time.sleep(0.01)
    assert "m2" in replies and "m3" in replies and "m1" not in replies
    assert replies["m2"][0] - t0 < 0.5 and replies["m2"][1]["contract"] == "operator"
    release.set()
    t.join(5)
    pool.shutdown(wait=True)
    assert "m1" in replies
