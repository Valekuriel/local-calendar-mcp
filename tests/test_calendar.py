"""Headless tests for the calendar store, stdio MCP and HTTP API."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from calendar_store import CalendarError, CalendarStore  # noqa: E402
from server import make_http_server  # noqa: E402


class StoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = CalendarStore(Path(self.tmp.name) / "events.json")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_create_list_update_delete(self) -> None:
        event = self.store.create_event("Dentist", "2026-12-21T10:00")
        self.assertEqual(event["end"], "2026-12-21T11:00")
        self.assertEqual(len(self.store.list_events(date="2026-12-21")), 1)
        self.assertEqual(self.store.list_events(date="2026-12-22"), [])

        updated = self.store.update_event(event["id"], title="Dentist check", start="2026-12-21T09:30", end="2026-12-21T10:15")
        self.assertEqual(updated["title"], "Dentist check")
        self.assertEqual(updated["start"], "2026-12-21T09:30")

        listed = self.store.list_events(start="2026-12-21T00:00", end="2026-12-21T23:59")
        self.assertEqual(len(listed), 1)

        removed = self.store.delete_event(event["id"])
        self.assertEqual(removed["id"], event["id"])
        self.assertEqual(self.store.list_events(date="2026-12-21"), [])

    def test_validation(self) -> None:
        with self.assertRaises(CalendarError):
            self.store.create_event("", "2026-12-21T10:00")
        with self.assertRaises(CalendarError):
            self.store.create_event("Bad range", "2026-12-21T10:00", "2026-12-21T09:00")
        with self.assertRaises(CalendarError):
            self.store.delete_event("missing")

    def test_upcoming(self) -> None:
        self.store.create_event("Past", "2026-12-20T10:00")
        self.store.create_event("Soon", "2026-12-21T12:00")
        self.store.create_event("Later", "2026-12-22T09:00")
        upcoming = self.store.upcoming_events("2026-12-21T08:00", limit=2)
        self.assertEqual([event["title"] for event in upcoming], ["Soon", "Later"])

    def test_data_persists_in_file(self) -> None:
        self.store.create_event("Persisted", "2026-12-21T10:00")
        second = CalendarStore(self.store.path)
        self.assertEqual(len(second.list_events(date="2026-12-21")), 1)


class StdioTests(unittest.TestCase):
    def test_stdio_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_path = Path(tmp) / "events.json"
            messages = [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "create_event", "arguments": {"title": "Call", "start": "2026-12-21T15:00"}}},
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "list_events", "arguments": {"date": "2026-12-21"}}},
            ]
            stdin = "".join(json.dumps(message) + "\n" for message in messages)
            result = subprocess.run(
                [sys.executable, str(ROOT / "server.py"), "--data", str(data_path)],
                input=stdin, capture_output=True, text=True, timeout=20, check=True,
            )
            responses = {item["id"]: item for item in (json.loads(line) for line in result.stdout.splitlines())}
            self.assertEqual(responses[1]["result"]["serverInfo"]["name"], "local-calendar")
            names = {tool["name"] for tool in responses[2]["result"]["tools"]}
            self.assertEqual(names, {"create_event", "list_events", "update_event", "delete_event", "upcoming_events"})
            created = json.loads(responses[3]["result"]["content"][0]["text"])
            listed = json.loads(responses[4]["result"]["content"][0]["text"])
            self.assertEqual(created["id"], listed[0]["id"])
            self.assertTrue(data_path.exists())


class HttpTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.server = make_http_server(CalendarStore(Path(self.tmp.name) / "events.json"), 0)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.tmp.cleanup()

    def request(self, method: str, path: str, body: object | None = None) -> tuple[int, object]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = Request(f"http://127.0.0.1:{self.port}{path}", data=data, method=method, headers={"Content-Type": "application/json"})
        try:
            with urlopen(req, timeout=5) as response:
                raw = response.read().decode("utf-8")
                ctype = response.headers.get("Content-Type", "")
                return response.status, json.loads(raw) if "json" in ctype else raw
        except HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def test_ui_and_mcp(self) -> None:
        status, page = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("Local Calendar", page)
        status, payload = self.request("POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        self.assertEqual(status, 200)
        self.assertEqual(payload["result"]["serverInfo"]["name"], "local-calendar")

    def test_rest_api(self) -> None:
        status, event = self.request("POST", "/api/events", {"title": "Lunch", "start": "2026-12-21T12:00", "end": "2026-12-21T13:00"})
        self.assertEqual(status, 201)
        status, events = self.request("GET", "/api/events?date=2026-12-21")
        self.assertEqual((status, len(events)), (200, 1))
        status, changed = self.request("PATCH", f"/api/events/{event['id']}", {"title": "Lunch with team"})
        self.assertEqual((status, changed["title"]), (200, "Lunch with team"))
        status, _ = self.request("DELETE", f"/api/events/{event['id']}")
        self.assertEqual(status, 200)
        status, events = self.request("GET", "/api/events?date=2026-12-21")
        self.assertEqual((status, events), (200, []))


if __name__ == "__main__":
    unittest.main()
