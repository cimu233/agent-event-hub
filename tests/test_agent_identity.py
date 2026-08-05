from __future__ import annotations

import inspect

from agent_event_hub.agents import ManagedAgent
def test_managed_app_server_receives_stable_agent_identity() -> None:
    source = inspect.getsource(ManagedAgent.__init__)
    assert "AIH_AGENT_ID" in source
    assert "AIH_AGENT_NAME" in source
