from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from agent_event_hub.database import Database
from agent_event_hub.models import Event, Subscription


def make_agent(db: Database, *, name: str = "测试任务", cwd: str = "/tmp") -> dict:
    agent = {"id": str(uuid.uuid4()), "name": name, "cwd": cwd, "model": None, "threadId": "thread-1",
             "activeTurnId": None, "status": "idle", "prompt": "", "pid": None}
    db.upsert_agent(agent)
    return agent


def test_event_validation_and_size_limit() -> None:
    with pytest.raises(ValueError):
        Event(topic="bad topic", source="test")
    with pytest.raises(ValueError):
        Event(topic="ok.topic", source="test", data={"blob": "x" * (64 * 1024)})


def test_event_idempotency_and_subscription_matching(tmp_path) -> None:
    db = Database(tmp_path / "hub.db")
    agent = make_agent(db)
    sub = Subscription(agent_id=agent["id"], topic_pattern="download.*", correlation_id="job-42", one_shot=True)
    db.add_subscription(sub)
    event = Event(topic="download.completed", source="browser", correlation_id="job-42", data={"path": "/tmp/a.zip"})
    created, _ = db.insert_event(event)
    assert created
    assert len(db.match_and_create_deliveries(event)) == 1
    created_again, _ = db.insert_event(event)
    assert not created_again
    assert len(db.due_deliveries()) == 1


def test_subscription_expiry_and_correlation(tmp_path) -> None:
    db = Database(tmp_path / "hub.db")
    agent = make_agent(db)
    expired = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    db.add_subscription(Subscription(agent_id=agent["id"], topic_pattern="file.*", expires_at=expired))
    db.add_subscription(Subscription(agent_id=agent["id"], topic_pattern="file.*", correlation_id="wanted"))
    event = Event(topic="file.created", source="fsevents", correlation_id="other")
    db.insert_event(event)
    assert db.match_and_create_deliveries(event) == []


def test_resolve_agent_by_attached_thread_id(tmp_path) -> None:
    db = Database(tmp_path / "hub.db")
    agent = make_agent(db, name="原任务")
    assert db.resolve_agent(thread_id="thread-1")["id"] == agent["id"]
    with pytest.raises(LookupError):
        db.resolve_agent(thread_id="missing-thread")


def test_existing_database_migrates_attached_column(tmp_path) -> None:
    import sqlite3

    path = tmp_path / "old.db"
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE agents (id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, cwd TEXT NOT NULL, "
                           "model TEXT, thread_id TEXT, active_turn_id TEXT, status TEXT NOT NULL, prompt TEXT NOT NULL, "
                           "pid INTEGER, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)")
    db = Database(path)
    with db.connect() as connection:
        columns = {row["name"] for row in connection.execute("PRAGMA table_info(agents)")}
    assert "attached" in columns


def test_ack_fail_retry_and_dead_letter(tmp_path) -> None:
    db = Database(tmp_path / "hub.db")
    agent = make_agent(db)
    sub = Subscription(agent_id=agent["id"], topic_pattern="process.exited")
    db.add_subscription(sub)
    event = Event(topic="process.exited", source="parent", data={"exitCode": 0})
    db.insert_event(event)
    db.match_and_create_deliveries(event)
    delivery = db.due_deliveries()[0]
    db.mark_delivered(delivery["id"], one_shot=False, subscription_id=sub.subscription_id)
    assert db.acknowledge(event.event_id) == 1
    assert db.retry_event(event.event_id) == 1
    for _ in range(5):
        current = db.due_deliveries()[0] if db.due_deliveries() else None
        if current:
            db.mark_failed(current["id"], "temporary")
            with db.connect() as connection:
                connection.execute("UPDATE deliveries SET next_attempt_at='2000-01-01T00:00:00+00:00' WHERE id=?", (current["id"],))
    pending = db.pending_for_agent(agent["id"])
    assert pending[0]["deliveryState"] == "dead"
