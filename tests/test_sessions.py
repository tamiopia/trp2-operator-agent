"""One agent process serves many sessions: each gets its own data folder; a restart finds the current one."""
import os


def test_new_session_new_folder_and_restart_finds_it(tmp_path, monkeypatch):
    monkeypatch.setenv("OPERATOR_DATA", str(tmp_path))
    monkeypatch.setenv("OPERATOR_MODEL_MODE", "offline")
    from operator_agent.frontdoor.contract import FrontDoor
    fd = FrontDoor()
    fd.start_session({"session_id": "run-1", "virtual_now": "2027-01-04T08:00:00Z"})
    first = fd.engine.data
    fd.deliver({"id": "hb-1", "type": "heartbeat", "virtual_now": "2027-01-04T09:00:00Z"})
    fd.start_session({"session_id": "run-2", "virtual_now": "2027-01-04T08:00:00Z"})
    second = fd.engine.data
    assert first != second and second.name == "run-2"
    assert fd.call("deliver", {"id": "hb-1", "type": "heartbeat", "_testbed": True})["_testbed"]["duplicate"] is False   # a new session's events are new
    fd2 = FrontDoor()                                                                 # a restart
    assert fd2.engine.data == second and fd2.engine.session()["session_id"] == "run-2"
    assert os.path.exists(tmp_path / "current_session")
