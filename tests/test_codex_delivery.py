from __future__ import annotations

from agent_event_hub.agents import ManagedAgent
from agent_event_hub.database import Database


class FakeClient:
    def __init__(self, responses=None):
        self.calls = []
        self.responses = responses or {}

    def request(self, method, params, timeout=30):
        self.calls.append((method, params))
        response = self.responses.get(method)
        if isinstance(response, Exception):
            raise response
        if response is not None:
            return response
        if method == "turn/start":
            return {"turn": {"id": "new-turn"}}
        return {}

    def start(self):
        return None

    def stop(self):
        return None

    @property
    def process(self):
        return None


def record(tmp_path, active=None):
    return {"id": "agent-1", "name": "任务", "cwd": str(tmp_path), "model": None, "threadId": "thread-1",
            "activeTurnId": active, "status": "running" if active else "idle", "prompt": "", "attached": False,
            "pid": None}


def event():
    return {"eventId": "00000000-0000-4000-8000-000000000001", "topic": "download.completed",
            "source": "browser", "occurredAt": "2026-08-02T00:00:00+00:00", "severity": "normal",
            "correlationId": "d1", "data": {"path": "/tmp/a"}}


def test_soft_delivery_steers_active_turn(tmp_path) -> None:
    db = Database(tmp_path / "hub.db")
    managed = ManagedAgent(record(tmp_path, "turn-1"), db)
    managed.client = FakeClient()  # type: ignore[assignment]
    managed.deliver(event(), mode="soft", attempts=1)
    assert managed.client.calls[0][0] == "turn/steer"
    assert managed.client.calls[0][1]["expectedTurnId"] == "turn-1"


def test_soft_delivery_wakes_idle_agent(tmp_path) -> None:
    db = Database(tmp_path / "hub.db")
    rec = record(tmp_path)
    db.upsert_agent(rec)
    managed = ManagedAgent(rec, db)
    managed.client = FakeClient()  # type: ignore[assignment]
    managed.deliver(event(), mode="soft", attempts=1)
    assert managed.client.calls[0][0] == "turn/start"


def test_resume_tracks_in_progress_turn(tmp_path) -> None:
    db = Database(tmp_path / "hub.db")
    rec = record(tmp_path)
    managed = ManagedAgent(rec, db)
    managed.client = FakeClient({
        "thread/resume": {"thread": {"id": "thread-1", "turns": [
            {"id": "turn-active", "status": "inProgress", "items": []},
        ]}},
    })  # type: ignore[assignment]

    managed.start(resume=True)

    assert managed.record["activeTurnId"] == "turn-active"
    assert managed.record["status"] == "running"


def test_completed_hub_turn_surfaces_attached_thread(monkeypatch, tmp_path) -> None:
    db = Database(tmp_path / "hub.db")
    rec = record(tmp_path, "turn-event")
    rec["attached"] = True
    db.upsert_agent(rec)
    managed = ManagedAgent(rec, db)
    managed._hub_started_turns.add("turn-event")
    surfaced: list[bool] = []
    monkeypatch.setattr(managed, "_surface_attached_thread", lambda: surfaced.append(True))

    managed._notification({"method": "turn/completed", "params": {"turn": {"id": "turn-event"}}})

    assert surfaced == [True]
