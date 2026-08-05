from __future__ import annotations

import json
from pathlib import Path


def test_generated_codex_protocol_contains_interrupt_primitives() -> None:
    schema_path = Path(__file__).parents[1] / "schemas" / "codex-app-server" / "codex_app_server_protocol.v2.schemas.json"
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    definitions = schema["definitions"]
    assert {"TurnStartParams", "TurnSteerParams", "TurnInterruptParams"} <= definitions.keys()
    steer_required = set(definitions["TurnSteerParams"]["required"])
    assert {"threadId", "input", "expectedTurnId"} <= steer_required
    interrupt_required = set(definitions["TurnInterruptParams"]["required"])
    assert {"threadId", "turnId"} <= interrupt_required
