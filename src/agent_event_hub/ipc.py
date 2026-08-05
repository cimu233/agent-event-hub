from __future__ import annotations

import json
import os
import socket
import socketserver
from pathlib import Path
from typing import Any

from .config import json_dumps
from .service import HubService


class _UnixHandler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        line = self.rfile.readline(1024 * 1024)
        try:
            request = json.loads(line)
            result = self.server.service.handle(request["action"], request.get("params"))  # type: ignore[attr-defined]
            response = {"ok": True, "result": result}
        except Exception as exc:
            response = {"ok": False, "error": {"type": type(exc).__name__, "message": str(exc)}}
        self.wfile.write((json_dumps(response) + "\n").encode("utf-8"))


class UnixServer(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True

    def __init__(self, path: str, service: HubService):
        self.service = service
        socket_path = Path(path)
        if socket_path.exists():
            socket_path.unlink()
        super().__init__(path, _UnixHandler)
        os.chmod(path, 0o600)


def ipc_request(path: str | Path, action: str, params: dict[str, Any] | None = None, timeout: float = 60) -> Any:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(timeout)
        client.connect(str(path))
        client.sendall((json_dumps({"action": action, "params": params or {}}) + "\n").encode("utf-8"))
        chunks = bytearray()
        while True:
            chunk = client.recv(65536)
            if not chunk:
                break
            chunks.extend(chunk)
            if b"\n" in chunk:
                break
    response = json.loads(chunks)
    if not response.get("ok"):
        raise RuntimeError(response.get("error", {}).get("message", "hub request failed"))
    return response.get("result")
