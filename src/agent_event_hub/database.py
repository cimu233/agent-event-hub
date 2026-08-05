from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .models import Event, Subscription, utc_now


SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS agents (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  cwd TEXT NOT NULL,
  model TEXT,
  thread_id TEXT,
  active_turn_id TEXT,
  status TEXT NOT NULL,
  prompt TEXT NOT NULL,
  attached INTEGER NOT NULL DEFAULT 0,
  pid INTEGER,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
  id TEXT PRIMARY KEY,
  topic TEXT NOT NULL,
  source TEXT NOT NULL,
  occurred_at TEXT NOT NULL,
  severity TEXT NOT NULL,
  correlation_id TEXT,
  data_json TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS subscriptions (
  id TEXT PRIMARY KEY,
  agent_id TEXT NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
  topic_pattern TEXT NOT NULL,
  correlation_id TEXT,
  mode TEXT NOT NULL,
  one_shot INTEGER NOT NULL,
  expires_at TEXT,
  cancel_process INTEGER NOT NULL,
  active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS deliveries (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  event_id TEXT NOT NULL REFERENCES events(id) ON DELETE CASCADE,
  subscription_id TEXT NOT NULL REFERENCES subscriptions(id) ON DELETE CASCADE,
  agent_id TEXT NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
  state TEXT NOT NULL,
  attempts INTEGER NOT NULL DEFAULT 0,
  next_attempt_at TEXT,
  last_error TEXT,
  delivered_at TEXT,
  acknowledged_at TEXT,
  UNIQUE(event_id, subscription_id)
);
CREATE INDEX IF NOT EXISTS idx_deliveries_due ON deliveries(state, next_attempt_at);
"""


class Database:
    def __init__(self, path: str | Path):
        self.path = str(path)
        self.initialize()

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        return connection

    def initialize(self) -> None:
        with self.connect() as connection:
            connection.executescript(SCHEMA)
            columns = {row["name"] for row in connection.execute("PRAGMA table_info(agents)")}
            if "attached" not in columns:
                connection.execute("ALTER TABLE agents ADD COLUMN attached INTEGER NOT NULL DEFAULT 0")

    def upsert_agent(self, agent: dict[str, Any]) -> None:
        now = utc_now()
        with self.connect() as connection:
            connection.execute(
                """INSERT INTO agents(id,name,cwd,model,thread_id,active_turn_id,status,prompt,attached,pid,created_at,updated_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET name=excluded.name,cwd=excluded.cwd,model=excluded.model,
                  thread_id=excluded.thread_id,active_turn_id=excluded.active_turn_id,status=excluded.status,
                  prompt=excluded.prompt,attached=excluded.attached,pid=excluded.pid,updated_at=excluded.updated_at""",
                (agent["id"], agent["name"], agent["cwd"], agent.get("model"), agent.get("threadId"),
                 agent.get("activeTurnId"), agent["status"], agent.get("prompt", ""), int(agent.get("attached", False)),
                 agent.get("pid"),
                 agent.get("createdAt", now), now),
            )

    def update_agent(self, agent_id: str, **fields: Any) -> None:
        mapping = {"threadId": "thread_id", "activeTurnId": "active_turn_id"}
        allowed = {"status", "thread_id", "active_turn_id", "pid"}
        columns: list[str] = []
        values: list[Any] = []
        for key, value in fields.items():
            column = mapping.get(key, key)
            if column not in allowed:
                continue
            columns.append(f"{column}=?")
            values.append(value)
        if not columns:
            return
        columns.append("updated_at=?")
        values.extend([utc_now(), agent_id])
        with self.connect() as connection:
            connection.execute(f"UPDATE agents SET {','.join(columns)} WHERE id=?", values)

    def get_agent(self, identity: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute("SELECT * FROM agents WHERE id=? OR name=?", (identity, identity)).fetchone()
        return self._agent_dict(row) if row else None

    def get_agent_by_thread_id(self, thread_id: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM agents WHERE thread_id=? ORDER BY updated_at DESC LIMIT 1", (thread_id,)
            ).fetchone()
        return self._agent_dict(row) if row else None

    def resolve_agent(self, *, identity: str | None = None, cwd: str | None = None,
                      thread_id: str | None = None) -> dict[str, Any]:
        if identity:
            agent = self.get_agent(identity)
            if not agent:
                raise LookupError(f"managed agent not found: {identity}")
            return agent
        if thread_id:
            agent = self.get_agent_by_thread_id(thread_id)
            if not agent or agent["status"] in {"stopped", "failed"}:
                raise LookupError(f"thread is not attached to Agent Event Hub: {thread_id}")
            return agent
        with self.connect() as connection:
            if cwd:
                rows = connection.execute("SELECT * FROM agents WHERE cwd=? AND status!='stopped' ORDER BY updated_at DESC", (cwd,)).fetchall()
            else:
                rows = connection.execute("SELECT * FROM agents WHERE status!='stopped' ORDER BY updated_at DESC").fetchall()
        if len(rows) == 1:
            return self._agent_dict(rows[0])
        if not rows:
            raise LookupError("this task is not managed by Agent Event Hub")
        raise LookupError("multiple managed agents match; provide the Chinese agent name")

    def list_agents(self) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute("SELECT * FROM agents ORDER BY updated_at DESC").fetchall()
        return [self._agent_dict(row) for row in rows]

    @staticmethod
    def _agent_dict(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"], "name": row["name"], "cwd": row["cwd"], "model": row["model"],
            "threadId": row["thread_id"], "activeTurnId": row["active_turn_id"], "status": row["status"],
            "prompt": row["prompt"], "attached": bool(row["attached"]), "pid": row["pid"],
            "createdAt": row["created_at"], "updatedAt": row["updated_at"],
        }

    def insert_event(self, event: Event) -> tuple[bool, dict[str, Any]]:
        with self.connect() as connection:
            cursor = connection.execute(
                "INSERT OR IGNORE INTO events(id,topic,source,occurred_at,severity,correlation_id,data_json,created_at) VALUES(?,?,?,?,?,?,?,?)",
                (event.event_id, event.topic, event.source, event.occurred_at, event.severity,
                 event.correlation_id, json.dumps(event.data, ensure_ascii=False), utc_now()),
            )
            created = cursor.rowcount == 1
            row = connection.execute("SELECT * FROM events WHERE id=?", (event.event_id,)).fetchone()
        return created, self._event_dict(row)

    @staticmethod
    def _event_dict(row: sqlite3.Row) -> dict[str, Any]:
        return {"eventId": row["id"], "topic": row["topic"], "source": row["source"],
                "occurredAt": row["occurred_at"], "severity": row["severity"],
                "correlationId": row["correlation_id"], "data": json.loads(row["data_json"])}

    def get_event(self, event_id: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone()
        return self._event_dict(row) if row else None

    def list_events(self, limit: int = 100) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute("SELECT * FROM events ORDER BY created_at DESC LIMIT ?", (min(limit, 500),)).fetchall()
        return [self._event_dict(row) for row in rows]

    def add_subscription(self, subscription: Subscription) -> dict[str, Any]:
        with self.connect() as connection:
            connection.execute(
                "INSERT INTO subscriptions(id,agent_id,topic_pattern,correlation_id,mode,one_shot,expires_at,cancel_process,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (subscription.subscription_id, subscription.agent_id, subscription.topic_pattern,
                 subscription.correlation_id, subscription.mode, int(subscription.one_shot),
                 subscription.expires_at, int(subscription.cancel_process), utc_now()),
            )
        return self.get_subscription(subscription.subscription_id)

    def get_subscription(self, subscription_id: str) -> dict[str, Any]:
        with self.connect() as connection:
            row = connection.execute("SELECT * FROM subscriptions WHERE id=?", (subscription_id,)).fetchone()
        if not row:
            raise LookupError("subscription not found")
        return self._subscription_dict(row)

    @staticmethod
    def _subscription_dict(row: sqlite3.Row) -> dict[str, Any]:
        return {"subscriptionId": row["id"], "agentId": row["agent_id"], "topicPattern": row["topic_pattern"],
                "correlationId": row["correlation_id"], "mode": row["mode"], "oneShot": bool(row["one_shot"]),
                "expiresAt": row["expires_at"], "cancelProcess": bool(row["cancel_process"]), "active": bool(row["active"])}

    def list_subscriptions(self, agent_id: str | None = None) -> list[dict[str, Any]]:
        with self.connect() as connection:
            if agent_id:
                rows = connection.execute("SELECT * FROM subscriptions WHERE agent_id=? ORDER BY created_at DESC", (agent_id,)).fetchall()
            else:
                rows = connection.execute("SELECT * FROM subscriptions ORDER BY created_at DESC").fetchall()
        return [self._subscription_dict(row) for row in rows]

    def remove_subscription(self, subscription_id: str) -> bool:
        with self.connect() as connection:
            return connection.execute("UPDATE subscriptions SET active=0 WHERE id=?", (subscription_id,)).rowcount == 1

    def match_and_create_deliveries(self, event: Event) -> list[dict[str, Any]]:
        now = utc_now()
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM subscriptions WHERE active=1 AND (expires_at IS NULL OR expires_at>?)", (now,)
            ).fetchall()
            matched = []
            for row in rows:
                sub = Subscription(agent_id=row["agent_id"], topic_pattern=row["topic_pattern"],
                    mode=row["mode"], correlation_id=row["correlation_id"], one_shot=bool(row["one_shot"]),
                    expires_at=row["expires_at"], cancel_process=bool(row["cancel_process"]), subscription_id=row["id"])
                if not sub.matches(event):
                    continue
                connection.execute(
                    "INSERT OR IGNORE INTO deliveries(event_id,subscription_id,agent_id,state,next_attempt_at) VALUES(?,?,?,'pending',?)",
                    (event.event_id, row["id"], row["agent_id"], now),
                )
                matched.append(self._subscription_dict(row))
        return matched

    def due_deliveries(self, limit: int = 50) -> list[dict[str, Any]]:
        now = utc_now()
        with self.connect() as connection:
            rows = connection.execute(
                """SELECT d.*,s.mode,s.one_shot,s.cancel_process,e.topic,e.source,e.occurred_at,e.severity,
                          e.correlation_id,e.data_json,a.name agent_name
                   FROM deliveries d JOIN subscriptions s ON s.id=d.subscription_id
                   JOIN events e ON e.id=d.event_id JOIN agents a ON a.id=d.agent_id
                   WHERE d.state IN ('pending','failed') AND d.attempts<5
                     AND (d.next_attempt_at IS NULL OR d.next_attempt_at<=?)
                   ORDER BY d.id LIMIT ?""", (now, limit)).fetchall()
        return [dict(row) for row in rows]

    def mark_delivered(self, delivery_id: int, *, one_shot: bool, subscription_id: str) -> None:
        with self.connect() as connection:
            connection.execute("UPDATE deliveries SET state='delivered',attempts=attempts+1,delivered_at=?,last_error=NULL WHERE id=?", (utc_now(), delivery_id))
            if one_shot:
                connection.execute("UPDATE subscriptions SET active=0 WHERE id=?", (subscription_id,))

    def mark_failed(self, delivery_id: int, error: str) -> None:
        with self.connect() as connection:
            row = connection.execute("SELECT attempts FROM deliveries WHERE id=?", (delivery_id,)).fetchone()
            attempts = (row["attempts"] if row else 0) + 1
            state = "dead" if attempts >= 5 else "failed"
            delay = min(60, 2 ** attempts)
            next_at = (datetime.now(timezone.utc) + timedelta(seconds=delay)).isoformat()
            connection.execute("UPDATE deliveries SET state=?,attempts=?,next_attempt_at=?,last_error=? WHERE id=?",
                               (state, attempts, next_at, error[:1000], delivery_id))

    def acknowledge(self, event_id: str) -> int:
        with self.connect() as connection:
            cursor = connection.execute("UPDATE deliveries SET state='acknowledged',acknowledged_at=? WHERE event_id=? AND state='delivered'", (utc_now(), event_id))
        return cursor.rowcount

    def fail_event(self, event_id: str, reason: str) -> int:
        with self.connect() as connection:
            rows = connection.execute("SELECT id FROM deliveries WHERE event_id=? AND state='delivered'", (event_id,)).fetchall()
        for row in rows:
            self.mark_failed(row["id"], reason)
        return len(rows)

    def retry_event(self, event_id: str) -> int:
        with self.connect() as connection:
            cursor = connection.execute("UPDATE deliveries SET state='pending',attempts=0,next_attempt_at=?,last_error=NULL WHERE event_id=?", (utc_now(), event_id))
        return cursor.rowcount

    def pending_for_agent(self, agent_id: str) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                """SELECT d.state,d.attempts,d.last_error,e.* FROM deliveries d JOIN events e ON e.id=d.event_id
                   WHERE d.agent_id=? AND d.state IN ('pending','failed','delivered','dead') ORDER BY e.created_at DESC""", (agent_id,)).fetchall()
        return [{**self._event_dict(row), "deliveryState": row["state"], "attempts": row["attempts"], "lastError": row["last_error"]} for row in rows]

    def cleanup(self, days: int = 7) -> int:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        with self.connect() as connection:
            cursor = connection.execute("DELETE FROM events WHERE created_at<?", (cutoff,))
        return cursor.rowcount
