# Agent Event Hub

> [!WARNING]
> **本项目已弃用并停止维护。** 源码仅用于研究和复盘，不建议继续安装或用于实际任务。

## 弃用原因

1. **等待期间节省的 Token 不足以抵消额外开销。** 本地同步命令在安静等待时通常只增加墙钟时间，模型不会持续生成 Token。Event Hub 会额外创建一次 Agent 回合，注入事件信封、重新加载对话上下文，并要求 ACK；对一次性构建或下载而言，这往往更慢，也更费 Token。
2. **Codex 的“对话引导”会削弱原任务的连续性。** 事件以新的用户消息和新回合进入任务后，模型可能优先响应这条引导，遗忘或偏离最初任务的目标、约束与未完成步骤。任务越长，这个风险越明显。
3. **桌面端与 App Server 的衔接仍不稳定。** 验收中出现过事件回合已写入底层线程、桌面端却未及时显示，以及恢复回合继承错误工具运行路径、导致命令和 ACK 失败的情况。维护这套链路的复杂度超过了实际收益。

对于普通的本地脚本、构建和下载，建议直接使用 Codex 自带的命令等待机制。它会占用等待时间，但安静等待本身几乎不消耗模型输出 Token。

以下内容保留为历史设计说明。

`agent-event-hub` lets programs push structured events to managed agents. It
uses Codex App Server's `turn/steer`, `turn/interrupt`, and `turn/start`
methods, so producers do not need to poll their own state from an agent loop.

```bash
aih daemon start
aih permissions check
aih agent run --name "下载整理" --cwd "$PWD" --prompt "等待下载完成后整理文件"
aih subscription add --agent "下载整理" --topic "download.completed" --one-shot
aih event emit download.completed --source browser --data '{"path":"/tmp/example.zip"}'
```

An existing Codex Desktop task can attach its own thread before subscribing:

```bash
aih agent attach --name "下载整理"
aih --json agent current
```

Inside Codex, `agent attach` reads `CODEX_THREAD_ID` automatically and resumes
that same thread through Codex App Server. A later event starts the next turn in
the original task. Use `--thread-id` only when attaching from an external shell.
Repeated attachment of the same live thread returns the existing managed agent.
After the event turn completes, the Hub opens the task's `codex://threads/...`
deep link so Codex Desktop refreshes and displays the result.

Native producer helpers are also available:

```bash
aih producer process --correlation-id build-42 -- make all
aih producer file --path /tmp/result.zip --timeout-seconds 600
aih producer browser-download --browser chrome --path /tmp/result.zip
```

The process helper waits on the child process, the file helper blocks on macOS
kqueue vnode notifications, and the browser helper is called from a browser's
download-completed callback.

The daemon stores state under `~/.agent-event-hub`, exposes a mode-0600 Unix
socket for the CLI, and listens on `127.0.0.1:17322` for token-authenticated
HTTP requests. Run `aih daemon token` to print the token when configuring a
local producer.

Managed turns receive sandbox access to `~/.agent-event-hub/ipc` during
`turn/start`. That directory contains only the Unix socket; the database and API
token remain outside the agent's writable roots. Managed turns also receive
network access up front because macOS classifies Unix socket connections as
network operations and the intended agents may operate browsers or webhooks.

Installation and first start verify background access to Documents, Desktop,
and Downloads. If macOS denies access, `aih permissions request` opens Full
Disk Access settings and reports the exact paths that failed. `agent run` also
checks its requested working directory before starting Codex.

## HTTP example

```bash
curl -X POST http://127.0.0.1:17322/v1/events \
  -H "Authorization: Bearer $(aih daemon token)" \
  -H "Content-Type: application/json" \
  -d '{"topic":"process.exited","source":"compiler","correlationId":"build-42","data":{"exitCode":0}}'
```

## MCP and Skill

`aih install` deploys the launch agent, a launchd-readable runtime under
`~/.agent-event-hub/venv`, and the `agent-event-interrupt` skill. It preserves
the current MCP registration choice: an existing `agent_event_hub` registration
is refreshed, while an absent registration stays absent.
