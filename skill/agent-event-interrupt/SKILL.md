---
name: agent-event-interrupt
description: Attach the current Codex thread to Agent Event Hub, subscribe to pushed external events, and wake, steer, or stop that same task without status polling. Use when a wait is expected to exceed 15 seconds, its duration is unknown, an external callback or hardware event must wake the agent, or a polling loop would otherwise be needed. Short waits of 15 seconds or less stay synchronous.
---

# Agent Event Interrupt

Use Agent Event Hub as an event-driven waiting boundary. Keep the producer,
subscription, and reaction independently observable. Resume the original Codex
task whenever `CODEX_THREAD_ID` is available.

Use `/Users/cimu_lumi/.agent-event-hub/venv/bin/aih` as the CLI path. If it is
missing, report that Agent Event Hub must be installed.

## Decision boundary

- Wait of 15 seconds or less: run synchronously.
- Longer, unknown, callback-driven, or hardware-driven wait: use the Hub.
- Never replace event-driven waiting with a shell polling loop.

Read [references/when-to-use.md](references/when-to-use.md) for the routing
checklist and attachment template.

## Workflow

1. Run the absolute CLI path plus `--json agent current`.
2. If it returns `managed: false` and `attachable: true`, attach the original
   task with the absolute CLI path plus `--json agent attach --name "<Chinese
   task name>"`. The CLI reads `CODEX_THREAD_ID` and the current directory.
   Re-run `agent current` and require `managed: true` with `attached: true`.
3. Choose a stable topic and a unique `correlationId`. Use a one-shot
   subscription for one completion and a continuous subscription for a stream.
4. Use `soft` for normal completion. Use `critical` only when continuing the
   active turn would be unsafe or invalid.
5. Register the subscription with a finite timeout when a deadline exists.
6. Connect the producer's process-exit notification, filesystem event, browser
   callback, blocking input, or webhook to `event_emit`. Preserve the topic and
   correlation ID.
7. After the subscription ID and producer hook are verified, report the task
   name, event, correlation ID, deadline, and producer hook. End the current
   turn so the Hub can start the next turn in this same task.
8. On delivery, verify `eventId`, `topic`, `source`, and `correlationId`. After
   success run the absolute CLI path plus `--json event ack <eventId>`. For a
   temporary failure use `--json event fail <eventId> --reason <reason>`.

## Safety

- Attach only the current `CODEX_THREAD_ID` unless the user explicitly selects
  another thread.
- Attached event turns are surfaced through the Codex thread deep link after
  completion so Desktop refreshes the original task.
- If `attachable: false`, stop before starting a long producer and report that
  this runtime does not expose a thread ID. Use `agent run` only when the user
  accepts a separate Hub-managed task.
- If a thread is already attached, treat `agent attach` as idempotent.
- If several managed agents share a directory, use the human-readable name.
- Keep `cancelProcess` false unless the process is Hub-managed and the user
  explicitly wants termination on a critical event.
- Treat delivery as at least once. Make downstream actions idempotent.
- Do not claim waiting has begun until subscription and producer setup both
  succeed.

Read [references/protocol.md](references/protocol.md) when choosing fields,
debugging delivery, or wiring a new producer.
