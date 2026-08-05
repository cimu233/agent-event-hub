from __future__ import annotations

import os
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from .codex_client import CodexAppServerClient, CodexProtocolError, event_prompt
from .config import default_paths
from .database import Database
from .models import utc_now


class ManagedAgent:
    def __init__(self, record: dict[str, Any], db: Database):
        self.record = record
        self.db = db
        self.client = CodexAppServerClient(
            on_notification=self._notification,
            environment={"AIH_AGENT_ID": record["id"], "AIH_AGENT_NAME": record["name"]},
            cwd=record["cwd"],
        )
        self._condition = threading.Condition()
        self._hub_started_turns: set[str] = set()

    def _notification(self, message: dict[str, Any]) -> None:
        method = message.get("method")
        params = message.get("params") or {}
        if method == "turn/started":
            turn = params.get("turn") or {}
            self.record["activeTurnId"] = turn.get("id")
            self.record["status"] = "running"
            self.db.update_agent(self.record["id"], activeTurnId=turn.get("id"), status="running")
        elif method == "turn/completed":
            turn = params.get("turn") or {}
            if turn.get("id") == self.record.get("activeTurnId"):
                self.record["activeTurnId"] = None
                self.record["status"] = "idle"
                self.db.update_agent(self.record["id"], activeTurnId=None, status="idle")
            turn_id = turn.get("id")
            if self.record.get("attached") and turn_id in self._hub_started_turns:
                self._hub_started_turns.discard(turn_id)
                self._surface_attached_thread()
        with self._condition:
            self._condition.notify_all()

    def start(self, *, resume: bool = False) -> None:
        self.client.start()
        self.record["pid"] = self.client.process.pid if self.client.process else None
        if resume and self.record.get("threadId"):
            result = self.client.request("thread/resume", {"threadId": self.record["threadId"]})
            turns = (result.get("thread") or {}).get("turns") or []
            active_turn = next((turn for turn in reversed(turns) if turn.get("status") == "inProgress"), None)
            self.record["activeTurnId"] = active_turn.get("id") if active_turn else None
        else:
            params: dict[str, Any] = {"cwd": self.record["cwd"]}
            if self.record.get("model"):
                params["model"] = self.record["model"]
            result = self.client.request("thread/start", params)
            self.record["threadId"] = result["thread"]["id"]
        self.record["status"] = "running" if self.record.get("activeTurnId") else "idle"
        self.db.upsert_agent(self.record)
        if not resume and self.record.get("prompt"):
            self.start_turn(f"【Agent Event Hub 托管任务】\n名称：{self.record['name']}\n\n{self.record['prompt']}")

    def start_turn(self, text: str) -> str:
        result = self.client.request("turn/start", {
            "threadId": self.record["threadId"], "cwd": self.record["cwd"],
            "input": [{"type": "text", "text": text}],
            "sandboxPolicy": {
                "type": "workspaceWrite",
                "writableRoots": [self.record["cwd"], str(default_paths().socket.parent)],
                "networkAccess": True,
            },
        })
        turn_id = result["turn"]["id"]
        self._hub_started_turns.add(turn_id)
        self.record["activeTurnId"] = turn_id
        self.record["status"] = "running"
        self.db.update_agent(self.record["id"], activeTurnId=turn_id, status="running")
        return turn_id

    def _surface_attached_thread(self) -> None:
        thread_id = self.record.get("threadId")
        if not thread_id:
            return
        subprocess.Popen(
            ["/usr/bin/open", f"codex://threads/{thread_id}"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
        )

    def deliver(self, event: dict[str, Any], *, mode: str, attempts: int) -> None:
        message = event_prompt(event, attempts=attempts, agent_name=self.record["name"])
        turn_id = self.record.get("activeTurnId")
        if mode == "critical" and turn_id:
            self.client.request("turn/interrupt", {"threadId": self.record["threadId"], "turnId": turn_id})
            deadline = time.monotonic() + 15
            with self._condition:
                while self.record.get("activeTurnId") and time.monotonic() < deadline:
                    self._condition.wait(timeout=0.5)
            if self.record.get("activeTurnId"):
                raise CodexProtocolError("turn did not reach interrupted state within 15 seconds")
            self.start_turn(message)
            return
        if turn_id:
            try:
                self.client.request("turn/steer", {
                    "threadId": self.record["threadId"], "expectedTurnId": turn_id,
                    "input": [{"type": "text", "text": message}],
                })
                return
            except CodexProtocolError:
                # The turn can complete between our state read and turn/steer.
                self.record["activeTurnId"] = None
                self.db.update_agent(self.record["id"], activeTurnId=None, status="idle")
        self.start_turn(message)

    def stop(self) -> None:
        turn_id = self.record.get("activeTurnId")
        if turn_id:
            try:
                self.client.request("turn/interrupt", {"threadId": self.record["threadId"], "turnId": turn_id}, timeout=10)
            except CodexProtocolError:
                pass
        self.client.stop()
        self.record["status"] = "stopped"
        self.record["activeTurnId"] = None
        self.db.update_agent(self.record["id"], status="stopped", activeTurnId=None, pid=None)


class AgentManager:
    def __init__(self, db: Database):
        self.db = db
        self.agents: dict[str, ManagedAgent] = {}
        self.lock = threading.RLock()

    def run(self, *, name: str, cwd: str, prompt: str, model: str | None = None) -> dict[str, Any]:
        path = str(Path(cwd).expanduser().resolve())
        if not Path(path).is_dir():
            raise ValueError(f"cwd is not a directory: {path}")
        if self.db.get_agent(name) and self.db.get_agent(name)["status"] != "stopped":
            raise ValueError(f"agent already exists: {name}")
        record = {"id": str(uuid.uuid4()), "name": name, "cwd": path, "prompt": prompt, "model": model,
                  "attached": False,
                  "threadId": None, "activeTurnId": None, "status": "starting", "pid": None, "createdAt": utc_now()}
        self.db.upsert_agent(record)
        managed = ManagedAgent(record, self.db)
        with self.lock:
            self.agents[record["id"]] = managed
        try:
            managed.start()
        except Exception:
            self.db.update_agent(record["id"], status="failed")
            raise
        return managed.record.copy()

    def attach(self, *, name: str, cwd: str, thread_id: str) -> dict[str, Any]:
        path = str(Path(cwd).expanduser().resolve())
        if not Path(path).is_dir():
            raise ValueError(f"cwd is not a directory: {path}")
        if not thread_id.strip():
            raise ValueError("thread_id is required")

        existing_thread = self.db.get_agent_by_thread_id(thread_id)
        if existing_thread and existing_thread["status"] not in {"stopped", "failed"}:
            managed = self.agents.get(existing_thread["id"])
            if managed:
                if not managed.record.get("attached"):
                    managed.record["attached"] = True
                    self.db.upsert_agent(managed.record)
                return managed.record.copy()
            raise ValueError(f"thread is registered but its agent is not live: {thread_id}")

        existing_name = self.db.get_agent(name)
        if existing_name and existing_name["status"] not in {"stopped", "failed"}:
            raise ValueError(f"agent already exists: {name}")

        reusable = existing_thread or existing_name
        record = {"id": reusable["id"] if reusable else str(uuid.uuid4()), "name": name, "cwd": path,
                  "prompt": "", "model": None, "attached": True,
                  "threadId": thread_id, "activeTurnId": None, "status": "attaching", "pid": None,
                  "createdAt": reusable["createdAt"] if reusable else utc_now()}
        self.db.upsert_agent(record)
        managed = ManagedAgent(record, self.db)
        with self.lock:
            self.agents[record["id"]] = managed
        try:
            managed.start(resume=True)
        except Exception:
            with self.lock:
                self.agents.pop(record["id"], None)
            self.db.update_agent(record["id"], status="failed", pid=None)
            raise
        return managed.record.copy()

    def resume_all(self) -> None:
        for record in self.db.list_agents():
            if record["status"] not in {"idle", "running", "starting"} or not record.get("threadId"):
                continue
            record["activeTurnId"] = None
            record["status"] = "recovering"
            self.db.upsert_agent(record)
            managed = ManagedAgent(record, self.db)
            try:
                managed.start(resume=True)
            except Exception:
                self.db.update_agent(record["id"], status="failed", activeTurnId=None, pid=None)
                continue
            with self.lock:
                self.agents[record["id"]] = managed

    def resolve_live(self, identity: str) -> ManagedAgent:
        record = self.db.get_agent(identity)
        if not record:
            raise LookupError(f"managed agent not found: {identity}")
        managed = self.agents.get(record["id"])
        if not managed:
            raise LookupError(f"agent is not live: {record['name']}")
        return managed

    def deliver(self, agent_id: str, event: dict[str, Any], *, mode: str, attempts: int) -> None:
        self.resolve_live(agent_id).deliver(event, mode=mode, attempts=attempts)

    def send(self, identity: str, message: str) -> dict[str, Any]:
        managed = self.resolve_live(identity)
        event = {"eventId": str(uuid.uuid4()), "topic": "agent.message", "source": "human", "occurredAt": utc_now(),
                 "severity": "normal", "correlationId": None, "data": {"message": message}}
        managed.deliver(event, mode="soft", attempts=1)
        return managed.record.copy()

    def stop(self, identity: str) -> dict[str, Any]:
        managed = self.resolve_live(identity)
        managed.stop()
        return managed.record.copy()

    def shutdown(self) -> None:
        for managed in list(self.agents.values()):
            managed.client.stop()
