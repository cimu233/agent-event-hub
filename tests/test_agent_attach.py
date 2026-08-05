from __future__ import annotations

from agent_event_hub.agents import AgentManager, ManagedAgent
from agent_event_hub.database import Database


def test_attach_resumes_existing_thread(monkeypatch, tmp_path) -> None:
    calls: list[tuple[bool, str]] = []

    def fake_start(self: ManagedAgent, *, resume: bool = False) -> None:
        calls.append((resume, self.record["threadId"]))
        self.record["status"] = "idle"
        self.record["pid"] = 123
        self.db.upsert_agent(self.record)

    monkeypatch.setattr(ManagedAgent, "start", fake_start)
    manager = AgentManager(Database(tmp_path / "hub.db"))
    result = manager.attach(name="原任务", cwd=str(tmp_path), thread_id="thread-1")

    assert calls == [(True, "thread-1")]
    assert result["name"] == "原任务"
    assert result["threadId"] == "thread-1"
    assert result["status"] == "idle"


def test_attach_is_idempotent_for_live_thread(monkeypatch, tmp_path) -> None:
    def fake_start(self: ManagedAgent, *, resume: bool = False) -> None:
        self.record["status"] = "idle"
        self.db.upsert_agent(self.record)

    monkeypatch.setattr(ManagedAgent, "start", fake_start)
    manager = AgentManager(Database(tmp_path / "hub.db"))
    first = manager.attach(name="原任务", cwd=str(tmp_path), thread_id="thread-1")
    second = manager.attach(name="另一名称", cwd=str(tmp_path), thread_id="thread-1")

    assert second["id"] == first["id"]
    assert len(manager.db.list_agents()) == 1


def test_reattach_upgrades_existing_record_to_attached(monkeypatch, tmp_path) -> None:
    def fake_start(self: ManagedAgent, *, resume: bool = False) -> None:
        self.record["status"] = "idle"
        self.db.upsert_agent(self.record)

    monkeypatch.setattr(ManagedAgent, "start", fake_start)
    manager = AgentManager(Database(tmp_path / "hub.db"))
    first = manager.attach(name="原任务", cwd=str(tmp_path), thread_id="thread-1")
    managed = manager.agents[first["id"]]
    managed.record["attached"] = False
    manager.db.upsert_agent(managed.record)

    result = manager.attach(name="原任务", cwd=str(tmp_path), thread_id="thread-1")

    assert result["attached"] is True
    assert manager.db.get_agent(first["id"])["attached"] is True


def test_attach_reuses_failed_record(monkeypatch, tmp_path) -> None:
    db = Database(tmp_path / "hub.db")
    failed = {"id": "failed-agent", "name": "原任务", "cwd": str(tmp_path), "model": None,
              "threadId": "thread-1", "activeTurnId": None, "status": "failed", "prompt": "", "pid": None}
    db.upsert_agent(failed)

    def fake_start(self: ManagedAgent, *, resume: bool = False) -> None:
        self.record["status"] = "idle"
        self.db.upsert_agent(self.record)

    monkeypatch.setattr(ManagedAgent, "start", fake_start)
    result = AgentManager(db).attach(name="原任务", cwd=str(tmp_path), thread_id="thread-1")

    assert result["id"] == "failed-agent"
    assert result["status"] == "idle"
    assert len(db.list_agents()) == 1
