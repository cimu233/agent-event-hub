from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from typing import Any

from .config import default_paths
from .ipc import ipc_request


TOOLS = [
    {"name": "event_hub_status", "description": "Check Agent Event Hub and whether this cwd maps to a managed agent.",
     "inputSchema": {"type": "object", "properties": {"agent": {"type": "string"}}}},
    {"name": "event_subscribe", "description": "Subscribe the current managed agent to pushed external events without polling.",
     "inputSchema": {"type": "object", "properties": {
         "topicPattern": {"type": "string"}, "agent": {"type": "string"}, "correlationId": {"type": "string"},
         "mode": {"type": "string", "enum": ["soft", "critical"]}, "oneShot": {"type": "boolean"},
         "timeoutSeconds": {"type": "integer", "minimum": 1}, "cancelProcess": {"type": "boolean"}},
         "required": ["topicPattern"]}},
    {"name": "event_unsubscribe", "description": "Disable an event subscription.",
     "inputSchema": {"type": "object", "properties": {"subscriptionId": {"type": "string"}}, "required": ["subscriptionId"]}},
    {"name": "event_emit", "description": "Publish a structured event for subscribed agents.",
     "inputSchema": {"type": "object", "properties": {
         "eventId": {"type": "string"}, "topic": {"type": "string"}, "source": {"type": "string"},
         "severity": {"type": "string", "enum": ["normal", "critical"]}, "correlationId": {"type": "string"},
         "data": {"type": "object"}}, "required": ["topic", "source"]}},
    {"name": "event_ack", "description": "Acknowledge successful handling of an event.",
     "inputSchema": {"type": "object", "properties": {"eventId": {"type": "string"}}, "required": ["eventId"]}},
    {"name": "event_fail", "description": "Report temporary event handling failure and schedule retry.",
     "inputSchema": {"type": "object", "properties": {"eventId": {"type": "string"}, "reason": {"type": "string"}}, "required": ["eventId", "reason"]}},
    {"name": "event_list_pending", "description": "List unacknowledged or failed events for the current managed agent.",
     "inputSchema": {"type": "object", "properties": {"agent": {"type": "string"}}}},
]


ACTION_MAP = {
    "event_subscribe": "subscription.add", "event_unsubscribe": "subscription.remove", "event_emit": "event.emit",
    "event_ack": "event.ack", "event_fail": "event.fail", "event_list_pending": "event.pending",
}


def _log(stage: str, message: dict[str, Any]) -> None:
    """Write protocol metadata to a private file without recording tool arguments."""
    try:
        path = default_paths().home / "mcp-protocol.log"
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"at": datetime.now(timezone.utc).isoformat(), "stage": stage,
                                     "id": message.get("id"), "method": message.get("method")}) + "\n")
        os.chmod(path, 0o600)
    except OSError:
        pass


def call_tool(name: str, arguments: dict[str, Any]) -> Any:
    paths = default_paths()
    arguments = dict(arguments)
    managed_agent_id = os.environ.get("AIH_AGENT_ID")
    current_thread_id = os.environ.get("CODEX_THREAD_ID")
    if name == "event_hub_status":
        status = ipc_request(paths.socket, "status")
        try:
            current = ipc_request(paths.socket, "agent.resolve", {
                "agent": arguments.get("agent") or managed_agent_id,
                "threadId": None if managed_agent_id else current_thread_id,
                "cwd": None if managed_agent_id or current_thread_id else os.getcwd(),
            })
        except Exception as exc:
            current = {"managed": False, "reason": str(exc)}
        return {**status, "currentAgent": current}
    action = ACTION_MAP.get(name)
    if not action:
        raise ValueError(f"unknown tool: {name}")
    if name in {"event_subscribe", "event_list_pending"}:
        if managed_agent_id:
            arguments.setdefault("agent", managed_agent_id)
        else:
            arguments.setdefault("cwd", os.getcwd())
    return ipc_request(paths.socket, action, arguments)


def serve() -> None:
    for line in sys.stdin:
        try:
            request = json.loads(line)
            _log("request", request)
            request_id = request.get("id")
            method = request.get("method")
            if method == "initialize":
                result = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                          "serverInfo": {"name": "agent_event_hub", "version": "0.1.0"}}
            elif method == "tools/list":
                result = {"tools": TOOLS}
            elif method == "tools/call":
                params = request.get("params") or {}
                try:
                    value = call_tool(params["name"], params.get("arguments") or {})
                    result = {"content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False, indent=2)}], "isError": False}
                except Exception as exc:
                    result = {"content": [{"type": "text", "text": str(exc)}], "isError": True}
            elif method in {"notifications/initialized", "ping"}:
                if request_id is None:
                    continue
                result = {}
            else:
                if request_id is None:
                    continue
                raise ValueError(f"method not supported: {method}")
            if request_id is not None:
                response = {"jsonrpc": "2.0", "id": request_id, "result": result}
                print(json.dumps(response, ensure_ascii=False), flush=True)
                _log("response", {"id": request_id, "method": method})
        except Exception as exc:
            request_id = locals().get("request_id")
            if request_id is not None:
                print(json.dumps({"jsonrpc": "2.0", "id": request_id,
                                  "error": {"code": -32603, "message": str(exc)}}, ensure_ascii=False), flush=True)
