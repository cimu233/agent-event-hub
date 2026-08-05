from __future__ import annotations

import os
import signal
import threading
from pathlib import Path

from .config import ensure_home, read_token
from .database import Database
from .http_api import HubHTTPServer
from .ipc import UnixServer
from .service import HubService


def run_daemon() -> None:
    paths = ensure_home()
    paths.pid.write_text(f"{os.getpid()}\n", encoding="utf-8")
    service = HubService(Database(paths.db))
    service.start()
    unix_server = UnixServer(str(paths.socket), service)
    http_server = HubHTTPServer(("127.0.0.1", int(os.environ.get("AIH_HTTP_PORT", "17322"))), service, read_token(paths))
    stop = threading.Event()

    def request_stop(signum: int, frame: object) -> None:
        stop.set()
        threading.Thread(target=unix_server.shutdown, daemon=True).start()
        threading.Thread(target=http_server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    unix_thread = threading.Thread(target=unix_server.serve_forever, name="unix-api", daemon=True)
    http_thread = threading.Thread(target=http_server.serve_forever, name="http-api", daemon=True)
    unix_thread.start()
    http_thread.start()
    stop.wait()
    service.stop()
    unix_server.server_close()
    http_server.server_close()
    if paths.socket.exists():
        paths.socket.unlink()
    paths.pid.unlink(missing_ok=True)
