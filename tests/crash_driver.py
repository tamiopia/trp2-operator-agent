"""Run one step in its own process (so a CRASH= point really kills it). Used by test_crash.py."""
import sys

import fake_brain
from helpers import ev, fresh_engine

from operator_agent.frontdoor.contract import FrontDoor

fake_brain.install()   # its own process: conftest.py doesn't run here
data, cmd, *rest = sys.argv[1:]
e, w, d = fresh_engine(tmp=data)
fd = FrontDoor(e)
if cmd == "start":
    fd.start_session({"session_id": "s1", "virtual_now": "2026-12-28T09:00:00Z"})
elif cmd == "reply":
    fd.deliver(ev(rest[0], "mail.reply", "2026-12-28T13:00:00Z", person_id=rest[1], text=rest[2]))
elif cmd == "heartbeat":
    fd.deliver(ev(rest[0], "heartbeat", rest[1]))
e.drain()
