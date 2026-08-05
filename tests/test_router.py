from __future__ import annotations

import time
import uuid

from agent_event_hub.database import Database
from agent_event_hub.models import Event, Subscription
from agent_event_hub.router import EventRouter


class FakeAgents:
    def __init__(self) -> None:
        self.calls = []
        self.fail = False

    def deliver(self, agent_id, event, *, mode, attempts):
        if self.fail:
            raise RuntimeError("offline")
        self.calls.append((agent_id, event, mode, attempts))


def wait_until(predicate, timeout=2):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


def setup(tmp_path):
    db = Database(tmp_path / "hub.db")
    agent_id = str(uuid.uuid4())
    db.upsert_agent({"id": agent_id, "name": "编译等待", "cwd": str(tmp_path), "model": None,
                     "threadId": "t", "activeTurnId": None, "status": "idle", "prompt": "", "pid": None})
    return db, agent_id


def test_router_pushes_soft_and_critical_events(tmp_path) -> None:
    db, agent_id = setup(tmp_path)
    db.add_subscription(Subscription(agent_id=agent_id, topic_pattern="build.*", mode="soft"))
    fake = FakeAgents()
    router = EventRouter(db, fake)  # type: ignore[arg-type]
    router.start()
    router.publish(Event(topic="build.completed", source="compiler"))
    assert wait_until(lambda: len(fake.calls) == 1)
    assert fake.calls[0][2] == "soft"
    router.publish(Event(topic="build.failed", source="compiler", severity="critical"))
    assert wait_until(lambda: len(fake.calls) == 2)
    assert fake.calls[1][2] == "critical"
    router.stop()


def test_router_records_failure_without_losing_event(tmp_path) -> None:
    db, agent_id = setup(tmp_path)
    db.add_subscription(Subscription(agent_id=agent_id, topic_pattern="serial.data"))
    fake = FakeAgents()
    fake.fail = True
    router = EventRouter(db, fake)  # type: ignore[arg-type]
    router.start()
    event = Event(topic="serial.data", source="uart", data={"frame": "AA55"})
    router.publish(event)
    assert wait_until(lambda: db.pending_for_agent(agent_id)[0]["attempts"] == 1)
    assert db.pending_for_agent(agent_id)[0]["deliveryState"] == "failed"
    router.stop()
