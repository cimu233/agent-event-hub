from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request

import pytest

from agent_event_hub.http_api import HubHTTPServer
from agent_event_hub.mcp_server import TOOLS


class FakeService:
    def handle(self, action, params=None):
        return {"action": action, "params": params or {}}


def test_http_requires_token_and_routes_event() -> None:
    server = HubHTTPServer(("127.0.0.1", 0), FakeService(), "secret")  # type: ignore[arg-type]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_port}/v1/events"
    body = json.dumps({"topic": "file.created", "source": "test"}).encode()
    with pytest.raises(urllib.error.HTTPError) as unauthorized:
        urllib.request.urlopen(urllib.request.Request(url, data=body, method="POST"))
    assert unauthorized.value.code == 401
    request = urllib.request.Request(url, data=body, method="POST",
                                     headers={"Authorization": "Bearer secret", "Content-Type": "application/json"})
    result = json.loads(urllib.request.urlopen(request).read())
    assert result["action"] == "event.emit"
    server.shutdown()
    server.server_close()


def test_mcp_exposes_required_tools() -> None:
    names = {tool["name"] for tool in TOOLS}
    assert names == {"event_hub_status", "event_subscribe", "event_unsubscribe", "event_emit",
                     "event_ack", "event_fail", "event_list_pending"}
