"""Kill the process at a chosen point, restart it, and check exactly once (interim scenario 2)."""
import json
import os
import subprocess
import sys


def run(data, *args, crash=None):
    env = {**os.environ, "PYTHONPATH": f".{os.pathsep}tests"}
    env.pop("CRASH", None)
    if crash:
        env["CRASH"] = crash
    return subprocess.run([sys.executable, "tests/crash_driver.py", str(data), *args], env=env, capture_output=True, text=True).returncode


def sent(data, person):
    return [m for m in json.load(open(data / "sandbox.json"))["sent"] if m["to"] == person]


def test_crash_after_send_then_restart_sends_once(tmp_path):
    assert run(tmp_path, "start", crash="after_send") == 17      # killed after the first mail left
    assert run(tmp_path, "start") == 0                            # restart: the queue re-offers the work
    for p in ("ana", "ben"):
        assert len(sent(tmp_path, p)) == 1


def test_crash_after_draft_on_followup_day(tmp_path):
    assert run(tmp_path, "start") == 0
    assert run(tmp_path, "heartbeat", "hb1", "2026-12-31T10:00:00Z", crash="after_draft") == 17
    assert run(tmp_path, "heartbeat", "hb1", "2026-12-31T10:00:00Z") == 0   # same event delivered again after restart
    for p in ("ana", "ben"):
        assert len(sent(tmp_path, p)) == 2                        # intro + exactly one follow-up each
