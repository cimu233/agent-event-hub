# Agent Event Hub routing guide

## Quick decision

```text
Expected wait <= 15 seconds
    -> Run synchronously in the current turn.

Expected wait > 15 seconds, unknown, callback-driven, or hardware-driven
    -> Check Hub management and attach the current thread when available.
```

The threshold concerns one waiting operation. A long task made of many short
commands does not automatically need the Hub.

## Attach the current task

```bash
AIH_BIN="/Users/cimu_lumi/.agent-event-hub/venv/bin/aih"
"$AIH_BIN" --json agent current
"$AIH_BIN" --json agent attach --name "<Chinese task name>"
"$AIH_BIN" --json agent current
```

`agent attach` reads `CODEX_THREAD_ID` automatically inside Codex. After the
second check returns `managed: true` and `attached: true`, create the
subscription, connect the real producer callback, and end the turn. The event
starts the next turn in the original task.

If `agent current` returns `attachable: false`, do not start a long producer or
poll. Ask before creating a separate task through `agent run`.

## One-line rule

Wait up to 15 seconds synchronously; for longer or unknown waits, attach the
current Codex thread to Agent Event Hub, subscribe before starting the producer,
then end the turn and let the event reopen the same task.
