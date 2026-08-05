from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any


class CodexProtocolError(RuntimeError):
    pass


class CodexAppServerClient:
    def __init__(self, *, codex_bin: str | None = None, on_notification: Callable[[dict[str, Any]], None] | None = None,
                 environment: dict[str, str] | None = None, cwd: str | None = None):
        self.codex_bin = codex_bin or shutil.which("codex") or "/Applications/ChatGPT.app/Contents/Resources/codex"
        self.on_notification = on_notification
        self.environment = environment or {}
        self.cwd = cwd
        self.process: subprocess.Popen[str] | None = None
        self._next_id = 1
        self._pending: dict[int, queue.Queue[dict[str, Any]]] = {}
        self._lock = threading.Lock()
        self._reader: threading.Thread | None = None

    def start(self) -> None:
        if self.process and self.process.poll() is None:
            return
        environment = os.environ.copy()
        for name in ("VIRTUAL_ENV", "PYTHONHOME", "PYTHONPATH", "OLDPWD"):
            environment.pop(name, None)
        environment.update(self.environment)
        self.process = subprocess.Popen(
            [self.codex_bin, "app-server", "--stdio"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            # App-server can be verbose. An unread stderr pipe eventually fills and
            # blocks the entire protocol process, so discard it at this layer.
            stderr=subprocess.DEVNULL, text=True, bufsize=1, start_new_session=True,
            env=environment, cwd=self.cwd,
        )
        self._reader = threading.Thread(target=self._read_loop, name="codex-app-server-reader", daemon=True)
        self._reader.start()
        self.request("initialize", {"clientInfo": {"name": "agent_event_hub", "title": "Agent Event Hub", "version": "0.1.0"}})
        self.notify("initialized", {})

    def _read_loop(self) -> None:
        assert self.process and self.process.stdout
        for line in self.process.stdout:
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                continue
            if "id" in message:
                pending = self._pending.get(message["id"])
                if pending:
                    pending.put(message)
            elif self.on_notification:
                self.on_notification(message)
        error = CodexProtocolError("Codex app-server exited")
        for pending in list(self._pending.values()):
            pending.put({"error": {"message": str(error)}})

    def _send(self, message: dict[str, Any]) -> None:
        if not self.process or self.process.poll() is not None or not self.process.stdin:
            raise CodexProtocolError("Codex app-server is not running")
        self.process.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
        self.process.stdin.flush()

    def request(self, method: str, params: dict[str, Any], timeout: float = 30) -> dict[str, Any]:
        with self._lock:
            request_id = self._next_id
            self._next_id += 1
            response_queue: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=1)
            self._pending[request_id] = response_queue
            self._send({"method": method, "id": request_id, "params": params})
        try:
            response = response_queue.get(timeout=timeout)
        except queue.Empty as exc:
            raise CodexProtocolError(f"timeout waiting for {method}") from exc
        finally:
            self._pending.pop(request_id, None)
        if "error" in response:
            raise CodexProtocolError(response["error"].get("message", str(response["error"])))
        return response.get("result", {})

    def notify(self, method: str, params: dict[str, Any]) -> None:
        self._send({"method": method, "params": params})

    def stop(self) -> None:
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()


def event_prompt(event: dict[str, Any], *, attempts: int = 1, agent_name: str | None = None) -> str:
    payload = json.dumps(event, ensure_ascii=False, indent=2)
    return (
        "【Agent Event Hub 主动事件】\n"
        f"受托管任务：{agent_name or '未命名'}\n"
        f"投递次数：{attempts}\n"
        "请先核对 eventId、topic、source 和 correlationId，再根据原任务继续处理。\n"
        "处理成功后使用 Agent Event Hub CLI 确认；暂时失败时使用 CLI fail。\n"
        f"确认命令：/Users/cimu_lumi/.agent-event-hub/venv/bin/aih --json event ack {event['eventId']}\n"
        f"失败命令：/Users/cimu_lumi/.agent-event-hub/venv/bin/aih --json event fail {event['eventId']} --reason <原因>\n"
        f"事件：\n{payload}"
    )
