"""Every test runs on the fake brain (tests/fake_brain.py) unless its module sets REAL_GROQ = True
(test_pi.py drives the real groq SDK against a fake HTTP server)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))


@pytest.fixture(autouse=True)
def _fake_brain(request, monkeypatch):
    if getattr(request.module, "REAL_GROQ", False):
        yield
        return
    import fake_brain
    from operator_agent.pi import runtime
    monkeypatch.setattr(runtime, "PROVIDERS", {**runtime.PROVIDERS, "groq": fake_brain.FakeBrainProvider})
    yield

import os as _os
_os.environ.setdefault("OPERATOR_DELIVER_WAIT_S", "0")   # in-process tests drain by hand: deliver never waits
_os.environ.setdefault("OPERATOR_START_WAIT_S", "0")     # nor does start_session
_os.environ.setdefault("OPERATOR_OWNER_ASK_SYNC", "1")   # the owner question runs in line, so a drain sees it
_os.environ.setdefault("OPERATOR_APPROVE_DESTRUCTIVE", "0")   # most tests place orders at once; one test turns it on
