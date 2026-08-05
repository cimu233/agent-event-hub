from __future__ import annotations

import os
import select
import subprocess
import time
from pathlib import Path
from typing import Any, Callable

from .models import Event

Publisher = Callable[[Event], dict[str, Any]]


def process_exit_event(command: list[str], *, publish: Publisher, topic: str = "process.exited",
                       correlation_id: str | None = None, cwd: str | None = None) -> tuple[int, dict[str, Any]]:
    """Wait on the child process and publish exactly once after wait() returns."""
    started = time.time()
    process = subprocess.Popen(command, cwd=cwd)
    exit_code = process.wait()
    result = publish(Event(topic=topic, source="process-adapter", correlation_id=correlation_id,
                           data={"command": command, "pid": process.pid, "exitCode": exit_code,
                                 "durationMs": round((time.time() - started) * 1000)}))
    return exit_code, result


def wait_for_file_once(path: str | Path, *, publish: Publisher, topic: str = "file.created",
                       correlation_id: str | None = None, timeout_seconds: float | None = None) -> dict[str, Any]:
    """Wait for a parent-directory vnode notification and publish when the path exists."""
    target = Path(path).expanduser().resolve()
    if target.exists():
        return publish(Event(topic=topic, source="kqueue-file-adapter", correlation_id=correlation_id,
                             data={"path": str(target), "alreadyExisted": True}))
    parent_fd = os.open(target.parent, os.O_RDONLY)
    kqueue = select.kqueue()
    try:
        change = select.kevent(parent_fd, filter=select.KQ_FILTER_VNODE,
                               flags=select.KQ_EV_ADD | select.KQ_EV_CLEAR,
                               fflags=select.KQ_NOTE_WRITE | select.KQ_NOTE_EXTEND | select.KQ_NOTE_RENAME)
        kqueue.control([change], 0, 0)
        deadline = time.monotonic() + timeout_seconds if timeout_seconds is not None else None
        while True:
            remaining = None if deadline is None else max(0.0, deadline - time.monotonic())
            events = kqueue.control(None, 1, remaining)
            if not events:
                raise TimeoutError(f"timed out waiting for file: {target}")
            # This check only follows a kernel vnode event; it is not time-based polling.
            if target.exists():
                return publish(Event(topic=topic, source="kqueue-file-adapter", correlation_id=correlation_id,
                                     data={"path": str(target), "alreadyExisted": False}))
    finally:
        kqueue.close()
        os.close(parent_fd)


def browser_download_completed(path: str | Path, *, publish: Publisher, browser: str,
                               correlation_id: str | None = None) -> dict[str, Any]:
    """Publish from a browser's native download-completed callback."""
    target = Path(path).expanduser().resolve()
    return publish(Event(topic="download.completed", source=f"{browser}-download-callback",
                         correlation_id=correlation_id,
                         data={"path": str(target), "browser": browser, "exists": target.exists()}))
