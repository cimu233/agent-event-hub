from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .agents import AgentManager
from .database import Database
from .models import Event, Subscription
from .router import EventRouter


class HubService:
    def __init__(self, db: Database):
        self.db = db
        self.agents = AgentManager(db)
        self.router = EventRouter(db, self.agents)

    def start(self) -> None:
        self.agents.resume_all()
        self.router.start()

    def stop(self) -> None:
        self.router.stop()
        self.agents.shutdown()

    def handle(self, action: str, params: dict[str, Any] | None = None) -> Any:
        params = params or {}
        if action == "permission.check":
            requested = params.get("paths") or [str(Path.home() / name) for name in ("Documents", "Desktop", "Downloads")]
            checks = []
            for raw_path in requested:
                path = Path(raw_path).expanduser().resolve()
                if not path.exists():
                    checks.append({"path": str(path), "readable": True, "skipped": True})
                    continue
                try:
                    with os.scandir(path) as entries:
                        next(entries, None)
                    checks.append({"path": str(path), "readable": True})
                except OSError as exc:
                    checks.append({"path": str(path), "readable": False, "error": str(exc)})
            return {"ok": all(item["readable"] for item in checks), "checks": checks}
        if action == "status":
            return {"ok": True, "pid": os.getpid(), "agents": self.db.list_agents(), "eventCount": len(self.db.list_events(500))}
        if action == "agent.run":
            permission = self.handle("permission.check", {"paths": [params["cwd"]]})
            if not permission["ok"]:
                raise PermissionError("后台服务无法读取目标工作目录；请先运行 aih permissions request，授权后重试")
            return self.agents.run(name=params["name"], cwd=params["cwd"], prompt=params.get("prompt", ""), model=params.get("model"))
        if action == "agent.attach":
            permission = self.handle("permission.check", {"paths": [params["cwd"]]})
            if not permission["ok"]:
                raise PermissionError("后台服务无法读取目标工作目录；请先运行 aih permissions request，授权后重试")
            return self.agents.attach(name=params["name"], cwd=params["cwd"], thread_id=params["threadId"])
        if action == "agent.send":
            return self.agents.send(params["agent"], params["message"])
        if action == "agent.stop":
            return self.agents.stop(params["agent"])
        if action == "agent.list":
            return self.db.list_agents()
        if action == "agent.resolve":
            return self.db.resolve_agent(identity=params.get("agent"), cwd=params.get("cwd"),
                                         thread_id=params.get("threadId"))
        if action == "event.emit":
            return self.router.publish(Event.from_dict(params))
        if action == "event.list":
            return self.db.list_events(int(params.get("limit", 100)))
        if action == "event.ack":
            return {"eventId": params["eventId"], "acknowledgedDeliveries": self.db.acknowledge(params["eventId"])}
        if action == "event.fail":
            count = self.db.fail_event(params["eventId"], params.get("reason", "agent reported temporary failure"))
            self.router.wake()
            return {"eventId": params["eventId"], "failedDeliveries": count}
        if action == "event.retry":
            count = self.db.retry_event(params["eventId"])
            self.router.wake()
            return {"eventId": params["eventId"], "retriedDeliveries": count}
        if action == "event.pending":
            agent = self.db.resolve_agent(identity=params.get("agent"), cwd=params.get("cwd"))
            return self.db.pending_for_agent(agent["id"])
        if action == "subscription.add":
            agent = self.db.resolve_agent(identity=params.get("agent"), cwd=params.get("cwd"))
            expires_at = params.get("expiresAt")
            if params.get("timeoutSeconds") is not None:
                expires_at = (datetime.now(timezone.utc) + timedelta(seconds=int(params["timeoutSeconds"]))).isoformat()
            subscription = Subscription(
                agent_id=agent["id"], topic_pattern=params["topicPattern"], mode=params.get("mode", "soft"),
                correlation_id=params.get("correlationId"), one_shot=bool(params.get("oneShot", False)),
                expires_at=expires_at, cancel_process=bool(params.get("cancelProcess", False)),
            )
            return self.db.add_subscription(subscription)
        if action == "subscription.list":
            if params.get("agent") or params.get("cwd"):
                agent = self.db.resolve_agent(identity=params.get("agent"), cwd=params.get("cwd"))
                return self.db.list_subscriptions(agent["id"])
            return self.db.list_subscriptions()
        if action == "subscription.remove":
            return {"subscriptionId": params["subscriptionId"], "removed": self.db.remove_subscription(params["subscriptionId"])}
        raise ValueError(f"unknown action: {action}")
