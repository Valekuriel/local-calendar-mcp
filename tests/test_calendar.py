"""Headless tests for the calendar and to-do store, stdio MCP and HTTP API."""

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
from todo_store import TodoStore  # noqa: E402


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


class TodoStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.store = TodoStore(Path(self.tmp.name) / "todos.json")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_create_list_complete_update_delete(self) -> None:
        first = self.store.create_todo("Write docs", notes="Short guide", due="2026-12-24")
        second = self.store.create_todo("Buy milk")
        self.assertEqual(set(first), {"id", "title", "notes", "due", "done", "created"})
        self.assertFalse(first["done"])
        self.assertEqual(second["due"], "")

        self.assertEqual(len(self.store.list_todos()), 2)
        done = self.store.complete_todo(first["id"])
        self.assertTrue(done["done"])
        self.assertEqual([todo["id"] for todo in self.store.list_todos("open")], [second["id"]])
        self.assertEqual([todo["id"] for todo in self.store.list_todos("done")], [first["id"]])

        reopened = self.store.complete_todo(first["id"], done=False)
        self.assertFalse(reopened["done"])

        changed = self.store.update_todo(second["id"], title="Buy oat milk", due="2026-12-22", notes="One liter")
        self.assertEqual((changed["title"], changed["due"], changed["notes"]), ("Buy oat milk", "2026-12-22", "One liter"))
        cleared = self.store.update_todo(second["id"], due="")
        self.assertEqual(cleared["due"], "")

        removed = self.store.delete_todo(first["id"])
        self.assertEqual(removed["id"], first["id"])
        self.assertEqual(len(self.store.list_todos()), 1)

    def test_validation(self) -> None:
        with self.assertRaises(CalendarError):
            self.store.create_todo("")
        with self.assertRaises(CalendarError):
            self.store.create_todo("Bad due", due="21.12.2026")
        with self.assertRaises(CalendarError):
            self.store.list_todos("unknown")
        with self.assertRaises(CalendarError):
            self.store.update_todo("missing", title="x")
        with self.assertRaises(CalendarError):
            self.store.update_todo(self.store.create_todo("X")["id"], done="yes")

    def test_data_persists_in_file(self) -> None:
        created = self.store.create_todo("Persisted")
        second = TodoStore(self.store.path)
        self.assertEqual(second.list_todos()[0]["id"], created["id"])


class StdioTests(unittest.TestCase):
    def test_stdio_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_path = Path(tmp) / "events.json"
            todos_path = Path(tmp) / "todos.json"
            messages = [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "create_event", "arguments": {"title": "Call", "start": "2026-12-21T15:00"}}},
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "list_events", "arguments": {"date": "2026-12-21"}}},
                {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "create_todo", "arguments": {"title": "Ship it", "due": "2026-12-31"}}},
                {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "update_todo", "arguments": {"id": "__ID__", "title": "Ship it now"}}},
                {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "complete_todo", "arguments": {"id": "__ID__"}}},
                {"jsonrpc": "2.0", "id": 8, "method": "tools/call", "params": {"name": "list_todos", "arguments": {"status": "done"}}},
                {"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "delete_todo", "arguments": {"id": "__ID__"}}},
            ]
            result = subprocess.run(
                [sys.executable, str(ROOT / "server.py"), "--data", str(data_path), "--todos", str(todos_path)],
                input="", capture_output=True, text=True, timeout=20, check=True,
            )
            self.assertEqual(result.stdout, "")
            # First run creates the ids; run twice so the todo flow has a real id.
            stdin = "".join(json.dumps(message) + "\n" for message in messages)
            result = subprocess.run(
                [sys.executable, str(ROOT / "server.py"), "--data", str(data_path), "--todos", str(todos_path)],
                input=stdin, capture_output=True, text=True, timeout=20, check=True,
            )
            raw = {item["id"]: item for item in (json.loads(line) for line in result.stdout.splitlines())}
            self.assertEqual(raw[1]["result"]["serverInfo"]["name"], "local-calendar")
            names = {tool["name"] for tool in raw[2]["result"]["tools"]}
            self.assertEqual(names, {
                "create_event", "list_events", "update_event", "delete_event", "upcoming_events",
                "create_todo", "list_todos", "complete_todo", "update_todo", "delete_todo",
            })
            created_event = json.loads(raw[3]["result"]["content"][0]["text"])
            listed = json.loads(raw[4]["result"]["content"][0]["text"])
            self.assertEqual(created_event["id"], listed[0]["id"])
            todo = json.loads(raw[5]["result"]["content"][0]["text"])
            self.assertTrue(data_path.exists())
            self.assertTrue(todos_path.exists())

            todo_messages = [message for message in messages[5:]]
            for message in todo_messages:
                if "arguments" in message.get("params", {}):
                    message["params"]["arguments"]["id"] = todo["id"]
            stdin = "".join(json.dumps(message) + "\n" for message in todo_messages)
            result = subprocess.run(
                [sys.executable, str(ROOT / "server.py"), "--data", str(data_path), "--todos", str(todos_path)],
                input=stdin, capture_output=True, text=True, timeout=20, check=True,
            )
            answers = [json.loads(line) for line in result.stdout.splitlines()]
            updated = json.loads(answers[1]["result"]["content"][0]["text"])
            self.assertEqual(updated["title"], "Ship it now")
            self.assertTrue(updated["due"] == "2026-12-31")
            completed = json.loads(answers[2]["result"]["content"][0]["text"])
            self.assertTrue(completed["done"])
            done_list = json.loads(answers[3]["result"]["content"][0]["text"])
            self.assertEqual([item["id"] for item in done_list], [todo["id"]])
            deleted = json.loads(answers[4]["result"]["content"][0]["text"])
            self.assertEqual(deleted["id"], todo["id"])


class HttpTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.server = make_http_server(CalendarStore(base / "events.json"), TodoStore(base / "todos.json"), 0)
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
        self.assertIn("To-dos", page)
        status, payload = self.request("POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        self.assertEqual(status, 200)
        self.assertEqual(payload["result"]["serverInfo"]["name"], "local-calendar")
        status, payload = self.request("POST", "/mcp", {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "create_todo", "arguments": {"title": "Via MCP"}}})
        self.assertEqual(status, 200)
        self.assertIn("Via MCP", payload["result"]["content"][0]["text"])

    def test_rest_api(self) -> None:
        status, event = self.request("POST", "/api/events", {"title": "Lunch", "start": "2026-12-21T12:00", "end": "2026-12-21T13:00"})
        self.assertEqual(status, 201)
        status, events = self.request("GET", "/api/events?date=2026-12-21")
        self.assertEqual((status, len(events)), (200, 1))
        status, changed = self.request("PATCH", f"/api/events/{event['id']}", {"title": "Lunch with team", "notes": "Bring slides"})
        self.assertEqual((status, changed["title"], changed["notes"]), (200, "Lunch with team", "Bring slides"))
        status, _ = self.request("DELETE", f"/api/events/{event['id']}")
        self.assertEqual(status, 200)
        status, events = self.request("GET", "/api/events?date=2026-12-21")
        self.assertEqual((status, events), (200, []))

    def test_todo_rest_api(self) -> None:
        status, todo = self.request("POST", "/api/todos", {"title": "Pay bills", "due": "2026-12-28", "notes": "Bank transfer"})
        self.assertEqual(status, 201)
        self.assertFalse(todo["done"])
        status, todos = self.request("GET", "/api/todos?status=open")
        self.assertEqual((status, len(todos)), (200, 1))
        status, changed = self.request("PATCH", f"/api/todos/{todo['id']}", {"done": True, "title": "Pay rent"})
        self.assertEqual((status, changed["done"], changed["title"]), (200, True, "Pay rent"))
        status, todos = self.request("GET", "/api/todos?status=done")
        self.assertEqual((status, [item["id"] for item in todos]), (200, [todo["id"]]))
        status, error = self.request("PATCH", "/api/todos/missing", {"done": True})
        self.assertEqual(status, 404)
        self.assertIn("error", error)
        status, bad = self.request("POST", "/api/todos", {"title": "Bad", "due": "tomorrow"})
        self.assertEqual(status, 400)
        self.assertIn("error", bad)
        status, _ = self.request("DELETE", f"/api/todos/{todo['id']}")
        self.assertEqual(status, 200)
        status, todos = self.request("GET", "/api/todos")
        self.assertEqual((status, todos), (200, []))


if __name__ == "__main__":
    unittest.main()
