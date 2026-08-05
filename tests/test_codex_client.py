from __future__ import annotations

import inspect

from agent_event_hub.codex_client import CodexAppServerClient


def test_app_server_stderr_is_not_left_as_an_unread_pipe() -> None:
    source = inspect.getsource(CodexAppServerClient.start)
    assert "stderr=subprocess.DEVNULL" in source


def test_client_sanitizes_python_environment_and_uses_task_cwd() -> None:
    source = inspect.getsource(CodexAppServerClient.start)
    assert '"VIRTUAL_ENV"' in source
    assert '"PYTHONPATH"' in source
    assert "cwd=self.cwd" in source
