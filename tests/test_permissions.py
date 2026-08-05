from __future__ import annotations

from agent_event_hub.database import Database
from agent_event_hub.service import HubService


def test_permission_check_reports_readable_and_missing_paths(tmp_path) -> None:
    service = HubService(Database(tmp_path / "hub.db"))
    result = service.handle("permission.check", {"paths": [str(tmp_path), str(tmp_path / "missing")]})
    assert result["ok"]
    assert result["checks"][0]["readable"]
    assert result["checks"][1]["skipped"]
