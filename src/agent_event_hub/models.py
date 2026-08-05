from __future__ import annotations

import fnmatch
import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

TOPIC_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}$")
MAX_DATA_BYTES = 64 * 1024
VALID_SEVERITIES = {"normal", "critical"}
VALID_MODES = {"soft", "critical"}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def validate_topic(topic: str, *, pattern: bool = False) -> str:
    if pattern:
        candidate = topic.replace("*", "a").replace("?", "a")
    else:
        candidate = topic
    if not TOPIC_RE.fullmatch(candidate):
        raise ValueError("topic must be 1-128 characters using letters, digits, '.', '_', ':', or '-'")
    return topic


@dataclass(frozen=True)
class Event:
    topic: str
    source: str
    data: dict[str, Any] = field(default_factory=dict)
    severity: str = "normal"
    correlation_id: str | None = None
    event_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    occurred_at: str = field(default_factory=utc_now)

    def __post_init__(self) -> None:
        validate_topic(self.topic)
        if self.severity not in VALID_SEVERITIES:
            raise ValueError("severity must be normal or critical")
        if not self.source or len(self.source) > 128:
            raise ValueError("source must be 1-128 characters")
        try:
            uuid.UUID(self.event_id)
        except ValueError as exc:
            raise ValueError("eventId must be a UUID") from exc
        encoded = json.dumps(self.data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(encoded) > MAX_DATA_BYTES:
            raise ValueError("event data exceeds 64 KiB")

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Event":
        return cls(
            event_id=raw.get("eventId") or str(uuid.uuid4()),
            topic=raw["topic"],
            source=raw.get("source") or "unknown",
            occurred_at=raw.get("occurredAt") or utc_now(),
            severity=raw.get("severity") or "normal",
            correlation_id=raw.get("correlationId"),
            data=raw.get("data") or {},
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "eventId": self.event_id,
            "topic": self.topic,
            "source": self.source,
            "occurredAt": self.occurred_at,
            "severity": self.severity,
            "correlationId": self.correlation_id,
            "data": self.data,
        }


@dataclass(frozen=True)
class Subscription:
    agent_id: str
    topic_pattern: str
    mode: str = "soft"
    correlation_id: str | None = None
    one_shot: bool = False
    expires_at: str | None = None
    cancel_process: bool = False
    subscription_id: str = field(default_factory=lambda: str(uuid.uuid4()))

    def __post_init__(self) -> None:
        validate_topic(self.topic_pattern, pattern=True)
        if self.mode not in VALID_MODES:
            raise ValueError("mode must be soft or critical")

    def matches(self, event: Event) -> bool:
        if not fnmatch.fnmatchcase(event.topic, self.topic_pattern):
            return False
        return self.correlation_id is None or self.correlation_id == event.correlation_id
