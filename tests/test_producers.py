from __future__ import annotations

import threading
import time

from agent_event_hub.producers import browser_download_completed, process_exit_event, wait_for_file_once


class Capture:
    def __init__(self):
        self.events = []

    def __call__(self, event):
        self.events.append(event)
        return event.to_dict()


def test_process_exit_uses_wait_and_emits(tmp_path) -> None:
    capture = Capture()
    exit_code, result = process_exit_event(["/usr/bin/true"], publish=capture, correlation_id="build-1")
    assert exit_code == 0
    assert result["topic"] == "process.exited"
    assert result["data"]["exitCode"] == 0


def test_file_adapter_uses_kqueue_notification(tmp_path) -> None:
    capture = Capture()
    target = tmp_path / "created.txt"

    def create_after_registration():
        time.sleep(0.1)
        target.write_text("ready", encoding="utf-8")

    thread = threading.Thread(target=create_after_registration)
    thread.start()
    result = wait_for_file_once(target, publish=capture, timeout_seconds=2)
    thread.join()
    assert result["topic"] == "file.created"
    assert result["data"]["alreadyExisted"] is False


def test_browser_callback_emits_download_event(tmp_path) -> None:
    capture = Capture()
    target = tmp_path / "archive.zip"
    target.write_bytes(b"zip")
    result = browser_download_completed(target, publish=capture, browser="chrome", correlation_id="download-1")
    assert result["topic"] == "download.completed"
    assert result["data"]["exists"] is True
