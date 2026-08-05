from __future__ import annotations

from agent_event_hub.cli import build_parser, execute


def test_event_fail_requires_reason() -> None:
    args = build_parser().parse_args(["event", "fail", "event-1", "--reason", "temporary"])
    assert args.event_command == "fail"
    assert args.reason == "temporary"


def test_process_producer_accepts_double_dash_separator() -> None:
    args = build_parser().parse_args(["producer", "process", "--", "/usr/bin/true"])
    assert args.program == ["--", "/usr/bin/true"]


def test_agent_attach_accepts_explicit_thread_id() -> None:
    args = build_parser().parse_args([
        "agent", "attach", "--name", "原任务", "--thread-id", "thread-1", "--cwd", "/tmp",
    ])
    assert args.agent_command == "attach"
    assert args.thread_id == "thread-1"


def test_agent_attach_requires_thread_context(monkeypatch) -> None:
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
    args = build_parser().parse_args(["agent", "attach", "--name", "原任务", "--cwd", "/tmp"])
    try:
        execute(args)
    except ValueError as exc:
        assert "thread ID is unavailable" in str(exc)
    else:
        raise AssertionError("missing thread ID should fail before IPC")


def test_agent_current_resolves_attached_desktop_thread(monkeypatch) -> None:
    monkeypatch.delenv("AIH_AGENT_ID", raising=False)
    monkeypatch.setenv("CODEX_THREAD_ID", "thread-1")
    monkeypatch.setattr("agent_event_hub.cli.request", lambda action, params=None: {
        "id": "agent-1", "threadId": params["threadId"], "name": "原任务",
    })
    args = build_parser().parse_args(["agent", "current"])

    result = execute(args)

    assert result["managed"] is True
    assert result["attached"] is True
    assert result["agent"]["threadId"] == "thread-1"


def test_agent_current_reports_attachable_thread(monkeypatch) -> None:
    monkeypatch.delenv("AIH_AGENT_ID", raising=False)
    monkeypatch.setenv("CODEX_THREAD_ID", "thread-1")

    def missing(action, params=None):
        raise RuntimeError("thread is not attached")

    monkeypatch.setattr("agent_event_hub.cli.request", missing)
    args = build_parser().parse_args(["agent", "current"])

    result = execute(args)

    assert result == {
        "managed": False,
        "attachable": True,
        "threadId": "thread-1",
        "reason": "current Codex thread is not attached to Agent Event Hub",
    }
