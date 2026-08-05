from __future__ import annotations

import hmac
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .config import json_dumps
from .service import HubService


class HubHTTPServer(ThreadingHTTPServer):
    def __init__(self, address: tuple[str, int], service: HubService, token: str):
        self.service = service
        self.token = token
        super().__init__(address, HubHTTPHandler)


class HubHTTPHandler(BaseHTTPRequestHandler):
    server: HubHTTPServer

    def log_message(self, format: str, *args: object) -> None:
        return

    def _authorized(self) -> bool:
        supplied = self.headers.get("Authorization", "")
        expected = f"Bearer {self.server.token}"
        return hmac.compare_digest(supplied, expected)

    def _json_body(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        if length > 128 * 1024:
            raise ValueError("request body too large")
        return json.loads(self.rfile.read(length) or b"{}")

    def _respond(self, status: int, body: object) -> None:
        encoded = json_dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def _dispatch(self) -> None:
        if not self._authorized():
            self._respond(401, {"error": "unauthorized"})
            return
        parsed = urlparse(self.path)
        try:
            if self.command == "GET" and parsed.path == "/v1/agents":
                result = self.server.service.handle("agent.list")
            elif self.command == "GET" and parsed.path == "/v1/events":
                result = self.server.service.handle("event.list", {"limit": parse_qs(parsed.query).get("limit", ["100"])[0]})
            elif self.command == "POST" and parsed.path == "/v1/events":
                result = self.server.service.handle("event.emit", self._json_body())
            elif self.command == "POST" and parsed.path == "/v1/subscriptions":
                result = self.server.service.handle("subscription.add", self._json_body())
            elif self.command == "POST" and parsed.path.startswith("/v1/events/") and parsed.path.endswith("/ack"):
                event_id = parsed.path.split("/")[3]
                result = self.server.service.handle("event.ack", {"eventId": event_id})
            else:
                self._respond(404, {"error": "not found"})
                return
            self._respond(200, result)
        except (ValueError, KeyError, LookupError, json.JSONDecodeError) as exc:
            self._respond(400, {"error": str(exc)})
        except Exception as exc:
            self._respond(500, {"error": str(exc)})

    do_GET = _dispatch
    do_POST = _dispatch
