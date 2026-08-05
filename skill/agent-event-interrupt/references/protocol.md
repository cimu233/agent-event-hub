# Agent Event Hub protocol

## Thread attachment

- Codex tasks expose their identity through `CODEX_THREAD_ID`.
- `aih agent attach --name <name>` registers that thread and calls
  `thread/resume` through the Hub-owned Codex App Server connection.
- A soft event starts the next turn in the attached original task after the
  current turn ends.
- `agent current` resolves `AIH_AGENT_ID` first, then `CODEX_THREAD_ID`.

## Event envelope

```json
{
  "eventId": "UUID",
  "topic": "download.completed",
  "source": "browser-adapter",
  "occurredAt": "2026-08-02T12:00:00+00:00",
  "severity": "normal",
  "correlationId": "download-42",
  "data": {"path": "/tmp/file.zip"}
}
```

- Topics contain letters, digits, `.`, `_`, `:`, and `-`, with 128 characters
  maximum. Subscription patterns additionally accept `*` and `?` wildcards.
- `severity` is `normal` or `critical`. Event data is a JSON object up to 64 KiB.
- Reusing an `eventId` is idempotent. Delivery is at least once until acknowledged.

## MCP tools

- `event_hub_status(agent?)`: inspect daemon health and resolve the current cwd.
- `event_subscribe(topicPattern, agent?, correlationId?, mode?, oneShot?,
  timeoutSeconds?, cancelProcess?)`: create a subscription.
- `event_unsubscribe(subscriptionId)`: disable a subscription.
- `event_emit(topic, source, eventId?, severity?, correlationId?, data?)`: publish.
- `event_ack(eventId)`: mark delivered copies handled.
- `event_fail(eventId, reason)`: schedule retry with bounded backoff.
- `event_list_pending(agent?)`: inspect pending, delivered, failed, and dead events.

Hosted Codex tasks use the equivalent `aih` CLI over the private Unix socket.
Use `aih --json event ack <eventId>` after success and
`aih --json event fail <eventId> --reason <reason>` for retryable failures.

## Delivery behavior

- Soft event plus active turn: `turn/steer` with `expectedTurnId`.
- Soft event plus idle task: `turn/start`.
- Critical event plus active turn: `turn/interrupt`, wait for completion, then
  `turn/start` with the event.
- A steer race caused by a just-finished turn falls back to `turn/start`.
- Five unsuccessful deliveries move the delivery to the dead state.

## Producer patterns

- Browser: emit from download progress completion or browser download callback.
- Child process: emit from the parent process after `wait()` returns.
- Files: use FSEvents or kqueue on macOS.
- Serial or hardware: use blocking reads and emit after parsing a complete frame.
- Remote systems: send a token-authenticated POST to `127.0.0.1:17322/v1/events`.
