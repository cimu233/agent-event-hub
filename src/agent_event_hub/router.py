from __future__ import annotations

import json
import threading
from typing import Any

from .agents import AgentManager
from .database import Database
from .models import Event


class EventRouter:
    def __init__(self, db: Database, agents: AgentManager):
        self.db = db
        self.agents = agents
        self._condition = threading.Condition()
        self._stop = False
        self._thread = threading.Thread(target=self._work, name="event-delivery-worker", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        with self._condition:
            self._stop = True
            self._condition.notify_all()
        self._thread.join(timeout=5)

    def publish(self, event: Event) -> dict[str, Any]:
        created, stored = self.db.insert_event(event)
        matched = self.db.match_and_create_deliveries(event) if created else []
        if matched:
            self.wake()
        return {**stored, "created": created, "matchedSubscriptions": len(matched)}

    def wake(self) -> None:
        with self._condition:
            self._condition.notify_all()

    def _work(self) -> None:
        while True:
            with self._condition:
                if self._stop:
                    return
            deliveries = self.db.due_deliveries()
            if not deliveries:
                with self._condition:
                    self._condition.wait(timeout=2.0)
                continue
            for delivery in deliveries:
                if self._stop:
                    return
                event = {
                    "eventId": delivery["event_id"], "topic": delivery["topic"], "source": delivery["source"],
                    "occurredAt": delivery["occurred_at"], "severity": delivery["severity"],
                    "correlationId": delivery["correlation_id"], "data": json.loads(delivery["data_json"]),
                }
                mode = "critical" if event["severity"] == "critical" or delivery["mode"] == "critical" else "soft"
                try:
                    self.agents.deliver(delivery["agent_id"], event, mode=mode, attempts=delivery["attempts"] + 1)
                    self.db.mark_delivered(delivery["id"], one_shot=bool(delivery["one_shot"]),
                                           subscription_id=delivery["subscription_id"])
                except Exception as exc:
                    self.db.mark_failed(delivery["id"], str(exc))
