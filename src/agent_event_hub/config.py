from __future__ import annotations

import json
import os
import secrets
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class HubPaths:
    home: Path
    db: Path
    socket: Path
    token: Path
    pid: Path
    stdout_log: Path
    stderr_log: Path


def default_paths() -> HubPaths:
    home = Path(os.environ.get("AIH_HOME", Path.home() / ".agent-event-hub")).expanduser()
    return HubPaths(
        home=home,
        db=home / "hub.sqlite3",
        socket=home / "ipc" / "hub.sock",
        token=home / "api-token",
        pid=home / "daemon.pid",
        stdout_log=home / "daemon.stdout.log",
        stderr_log=home / "daemon.stderr.log",
    )


def ensure_home(paths: HubPaths | None = None) -> HubPaths:
    paths = paths or default_paths()
    paths.home.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(paths.home, 0o700)
    paths.socket.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(paths.socket.parent, 0o700)
    if not paths.token.exists():
        fd = os.open(paths.token, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(secrets.token_urlsafe(32))
            handle.write("\n")
    else:
        os.chmod(paths.token, 0o600)
    return paths


def read_token(paths: HubPaths | None = None) -> str:
    paths = ensure_home(paths)
    return paths.token.read_text(encoding="utf-8").strip()


def json_dumps(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))
