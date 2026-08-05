from __future__ import annotations

import inspect

from agent_event_hub.agents import ManagedAgent


def test_managed_turn_pregrants_only_hub_ipc_directory() -> None:
    source = inspect.getsource(ManagedAgent.start_turn)
    assert "default_paths().socket.parent" in source
    assert '"networkAccess": True' in source
