from __future__ import annotations

import argparse
import json
import os
import plistlib
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from .config import default_paths, ensure_home, read_token
from .daemon import run_daemon
from .ipc import ipc_request
from .mcp_server import serve as serve_mcp
from .models import Event
from .producers import browser_download_completed, process_exit_event, wait_for_file_once

LABEL = "com.cimu.agent-event-hub"


def _aih_executable() -> str:
    managed = default_paths().home / "venv" / "bin" / "aih"
    if managed.exists():
        return str(managed)
    candidate = shutil.which("aih")
    if candidate:
        return candidate
    return str(Path(sys.executable).with_name("aih"))


def _launch_agent_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def write_launch_agent() -> Path:
    paths = ensure_home()
    target = _launch_agent_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "Label": LABEL,
        "ProgramArguments": [_aih_executable(), "_daemon-run"],
        "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False},
        "ProcessType": "Background",
        "StandardOutPath": str(paths.stdout_log),
        "StandardErrorPath": str(paths.stderr_log),
        "EnvironmentVariables": {"AIH_HOME": str(paths.home), "AIH_HTTP_PORT": "17322"},
    }
    target.write_bytes(plistlib.dumps(payload, sort_keys=True))
    os.chmod(target, 0o644)
    return target


def daemon_start() -> dict[str, Any]:
    paths = ensure_home()
    try:
        status = ipc_request(paths.socket, "status", timeout=1)
        status["permissions"] = ipc_request(paths.socket, "permission.check", timeout=2)
        return status
    except Exception:
        pass
    plist = write_launch_agent()
    domain = f"gui/{os.getuid()}"
    subprocess.run(["launchctl", "bootout", domain, str(plist)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    result = subprocess.run(["launchctl", "bootstrap", domain, str(plist)], capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or "launchctl bootstrap failed")
    subprocess.run(["launchctl", "kickstart", "-k", f"{domain}/{LABEL}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.monotonic() + 15
    last_error = "daemon socket did not appear"
    while time.monotonic() < deadline:
        try:
            status = ipc_request(paths.socket, "status", timeout=1)
            status["permissions"] = ipc_request(paths.socket, "permission.check", timeout=2)
            return status
        except Exception as exc:
            last_error = str(exc)
            time.sleep(0.2)
    raise RuntimeError(last_error)


def daemon_stop() -> dict[str, Any]:
    paths = default_paths()
    plist = _launch_agent_path()
    domain = f"gui/{os.getuid()}"
    result = subprocess.run(["launchctl", "bootout", domain, str(plist)], capture_output=True, text=True)
    if result.returncode and paths.pid.exists():
        try:
            os.kill(int(paths.pid.read_text().strip()), signal.SIGTERM)
        except (ValueError, ProcessLookupError):
            pass
    deadline = time.monotonic() + 5
    while paths.socket.exists() and time.monotonic() < deadline:
        time.sleep(0.1)
    return {"stopped": not paths.socket.exists()}


def install_components() -> dict[str, Any]:
    project_root = Path(__file__).resolve().parents[2]
    paths = ensure_home()
    runtime_venv = paths.home / "venv"
    python = shutil.which("python3.11") or sys.executable
    if not (runtime_venv / "bin" / "python").exists():
        subprocess.run([python, "-m", "venv", str(runtime_venv)], check=True)
    subprocess.run([str(runtime_venv / "bin" / "pip"), "install", "--force-reinstall", str(project_root)], check=True)
    runtime_aih = str(runtime_venv / "bin" / "aih")
    source_skill = project_root / "skill" / "agent-event-interrupt"
    target_skill = Path.home() / ".codex" / "skills" / "agent-event-interrupt"
    if not source_skill.exists():
        raise RuntimeError(f"bundled skill is missing: {source_skill}")
    target_skill.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source_skill, target_skill, dirs_exist_ok=True)
    codex = shutil.which("codex") or "/Applications/ChatGPT.app/Contents/Resources/codex"
    existing = subprocess.run([codex, "mcp", "get", "agent_event_hub"], capture_output=True)
    mcp_registered = existing.returncode == 0
    if mcp_registered:
        subprocess.run([codex, "mcp", "remove", "agent_event_hub"], check=True, capture_output=True)
        subprocess.run([codex, "mcp", "add", "agent_event_hub", "--", runtime_aih, "mcp", "serve"], check=True)
    status = daemon_start()
    required_paths = [str(project_root), str(Path.home() / "Documents"), str(Path.home() / "Desktop"), str(Path.home() / "Downloads")]
    permissions = ipc_request(default_paths().socket, "permission.check", {"paths": required_paths})
    if not permissions["ok"]:
        open_privacy_settings()
        denied = ", ".join(item["path"] for item in permissions["checks"] if not item["readable"])
        raise PermissionError(f"后台权限尚未授予：{denied}。已打开完全磁盘访问设置；授权后重新运行 aih install")
    return {"skill": str(target_skill), "mcp": "updated" if mcp_registered else "not registered",
            "daemon": status, "permissions": permissions}


def open_privacy_settings() -> None:
    subprocess.run(["/usr/bin/open", "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles"], check=False)


def check_permissions() -> dict[str, Any]:
    status = daemon_start()
    permissions = status.get("permissions") or request("permission.check")
    return permissions


def request_permissions() -> dict[str, Any]:
    permissions = check_permissions()
    if not permissions["ok"]:
        open_privacy_settings()
        permissions["settingsOpened"] = True
        permissions["nextStep"] = "在完全磁盘访问中授权 Python/Codex 后，重新运行 aih permissions check"
    else:
        permissions["settingsOpened"] = False
    return permissions


def request(action: str, params: dict[str, Any] | None = None) -> Any:
    return ipc_request(default_paths().socket, action, params)


def _json_arg(value: str) -> dict[str, Any]:
    parsed = json.loads(value)
    if not isinstance(parsed, dict):
        raise argparse.ArgumentTypeError("JSON data must be an object")
    return parsed


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="aih", description="Agent Event Hub")
    parser.add_argument("--json", action="store_true", help="print machine-readable JSON")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("install", help="install the daemon and global skill; preserve MCP registration state")
    commands.add_parser("_daemon-run", help=argparse.SUPPRESS)

    daemon = commands.add_parser("daemon")
    daemon_sub = daemon.add_subparsers(dest="daemon_command", required=True)
    daemon_sub.add_parser("start")
    daemon_sub.add_parser("stop")
    daemon_sub.add_parser("status")
    daemon_sub.add_parser("token")

    permissions = commands.add_parser("permissions")
    permissions_sub = permissions.add_subparsers(dest="permissions_command", required=True)
    permissions_sub.add_parser("check")
    permissions_sub.add_parser("request")

    agent = commands.add_parser("agent")
    agent_sub = agent.add_subparsers(dest="agent_command", required=True)
    run = agent_sub.add_parser("run")
    run.add_argument("--name", required=True)
    run.add_argument("--cwd", required=True)
    run.add_argument("--prompt", required=True)
    run.add_argument("--model")
    attach = agent_sub.add_parser("attach")
    attach.add_argument("--name", required=True)
    attach.add_argument("--thread-id")
    attach.add_argument("--cwd", default=os.getcwd())
    send = agent_sub.add_parser("send")
    send.add_argument("--agent", required=True)
    send.add_argument("message")
    status = agent_sub.add_parser("status")
    status.add_argument("--agent")
    agent_sub.add_parser("current")
    stop = agent_sub.add_parser("stop")
    stop.add_argument("--agent", required=True)

    event = commands.add_parser("event")
    event_sub = event.add_subparsers(dest="event_command", required=True)
    emit = event_sub.add_parser("emit")
    emit.add_argument("topic")
    emit.add_argument("--source", default="cli")
    emit.add_argument("--severity", choices=["normal", "critical"], default="normal")
    emit.add_argument("--correlation-id")
    emit.add_argument("--event-id")
    emit.add_argument("--data", type=_json_arg, default={})
    listing = event_sub.add_parser("list")
    listing.add_argument("--limit", type=int, default=100)
    for name in ("ack", "retry"):
        sub = event_sub.add_parser(name)
        sub.add_argument("event_id")
    fail = event_sub.add_parser("fail")
    fail.add_argument("event_id")
    fail.add_argument("--reason", required=True)

    subscription = commands.add_parser("subscription")
    subscription_sub = subscription.add_subparsers(dest="subscription_command", required=True)
    add = subscription_sub.add_parser("add")
    add.add_argument("--agent", required=True)
    add.add_argument("--topic", required=True)
    add.add_argument("--correlation-id")
    add.add_argument("--mode", choices=["soft", "critical"], default="soft")
    add.add_argument("--one-shot", action="store_true")
    add.add_argument("--timeout-seconds", type=int)
    add.add_argument("--cancel-process", action="store_true")
    sub_list = subscription_sub.add_parser("list")
    sub_list.add_argument("--agent")
    remove = subscription_sub.add_parser("remove")
    remove.add_argument("subscription_id")

    producer = commands.add_parser("producer")
    producer_sub = producer.add_subparsers(dest="producer_command", required=True)
    process = producer_sub.add_parser("process")
    process.add_argument("--topic", default="process.exited")
    process.add_argument("--correlation-id")
    process.add_argument("--cwd")
    process.add_argument("program", nargs=argparse.REMAINDER)
    file_wait = producer_sub.add_parser("file")
    file_wait.add_argument("--path", required=True)
    file_wait.add_argument("--topic", default="file.created")
    file_wait.add_argument("--correlation-id")
    file_wait.add_argument("--timeout-seconds", type=float)
    download = producer_sub.add_parser("browser-download")
    download.add_argument("--path", required=True)
    download.add_argument("--browser", required=True)
    download.add_argument("--correlation-id")

    mcp = commands.add_parser("mcp")
    mcp_sub = mcp.add_subparsers(dest="mcp_command", required=True)
    mcp_sub.add_parser("serve")
    return parser


def execute(args: argparse.Namespace) -> Any:
    if args.command == "_daemon-run":
        run_daemon()
        return None
    if args.command == "install":
        return install_components()
    if args.command == "permissions":
        return check_permissions() if args.permissions_command == "check" else request_permissions()
    if args.command == "daemon":
        if args.daemon_command == "start": return daemon_start()
        if args.daemon_command == "stop": return daemon_stop()
        if args.daemon_command == "status": return request("status")
        if args.daemon_command == "token": return {"token": read_token()}
    if args.command == "agent":
        if args.agent_command == "run":
            return request("agent.run", {"name": args.name, "cwd": args.cwd, "prompt": args.prompt, "model": args.model})
        if args.agent_command == "attach":
            thread_id = args.thread_id or os.environ.get("CODEX_THREAD_ID")
            if not thread_id:
                raise ValueError("thread ID is unavailable; pass --thread-id or run inside a Codex task")
            return request("agent.attach", {"name": args.name, "cwd": args.cwd, "threadId": thread_id})
        if args.agent_command == "send": return request("agent.send", {"agent": args.agent, "message": args.message})
        if args.agent_command == "status":
            agents = request("agent.list")
            return next((agent for agent in agents if agent["id"] == args.agent or agent["name"] == args.agent), None) if args.agent else agents
        if args.agent_command == "current":
            agent_id = os.environ.get("AIH_AGENT_ID")
            thread_id = os.environ.get("CODEX_THREAD_ID")
            if agent_id:
                return {"managed": True, "agent": request("agent.resolve", {"agent": agent_id})}
            if thread_id:
                try:
                    return {"managed": True, "attached": True,
                            "agent": request("agent.resolve", {"threadId": thread_id})}
                except RuntimeError:
                    return {"managed": False, "attachable": True, "threadId": thread_id,
                            "reason": "current Codex thread is not attached to Agent Event Hub"}
            return {"managed": False, "attachable": False,
                    "reason": "CODEX_THREAD_ID is absent; pass --thread-id to agent attach or use agent run"}
        if args.agent_command == "stop": return request("agent.stop", {"agent": args.agent})
    if args.command == "event":
        if args.event_command == "emit":
            params = {"topic": args.topic, "source": args.source, "severity": args.severity,
                      "correlationId": args.correlation_id, "data": args.data}
            if args.event_id: params["eventId"] = args.event_id
            return request("event.emit", params)
        if args.event_command == "list": return request("event.list", {"limit": args.limit})
        if args.event_command == "ack": return request("event.ack", {"eventId": args.event_id})
        if args.event_command == "fail": return request("event.fail", {"eventId": args.event_id, "reason": args.reason})
        if args.event_command == "retry": return request("event.retry", {"eventId": args.event_id})
    if args.command == "subscription":
        if args.subscription_command == "add":
            return request("subscription.add", {"agent": args.agent, "topicPattern": args.topic,
                "correlationId": args.correlation_id, "mode": args.mode, "oneShot": args.one_shot,
                "timeoutSeconds": args.timeout_seconds, "cancelProcess": args.cancel_process})
        if args.subscription_command == "list": return request("subscription.list", {"agent": args.agent} if args.agent else {})
        if args.subscription_command == "remove": return request("subscription.remove", {"subscriptionId": args.subscription_id})
    if args.command == "producer":
        publish = lambda event: request("event.emit", event.to_dict())
        if args.producer_command == "process":
            program = args.program[1:] if args.program and args.program[0] == "--" else args.program
            if not program:
                raise ValueError("producer process requires a command after --")
            exit_code, result = process_exit_event(program, publish=publish, topic=args.topic,
                                                   correlation_id=args.correlation_id, cwd=args.cwd)
            return {"exitCode": exit_code, "event": result}
        if args.producer_command == "file":
            return wait_for_file_once(args.path, publish=publish, topic=args.topic,
                                      correlation_id=args.correlation_id, timeout_seconds=args.timeout_seconds)
        if args.producer_command == "browser-download":
            return browser_download_completed(args.path, publish=publish, browser=args.browser,
                                              correlation_id=args.correlation_id)
    if args.command == "mcp" and args.mcp_command == "serve":
        serve_mcp()
        return None
    raise RuntimeError("unhandled command")


def _human_print(result: Any) -> None:
    if isinstance(result, dict) and "token" in result:
        print(result["token"])
    elif result is not None:
        print(json.dumps(result, ensure_ascii=False, indent=2))


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    try:
        result = execute(args)
        if result is not None:
            if args.json:
                print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
            else:
                _human_print(result)
    except Exception as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        else:
            parser.exit(1, f"错误：{exc}\n")


if __name__ == "__main__":
    main()
