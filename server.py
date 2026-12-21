"""Local calendar and to-do MCP server with stdio and HTTP transport (127.0.0.1 only)."""

from __future__ import annotations

import argparse
import json
import os
import sys
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from calendar_store import CalendarError, CalendarStore
from todo_store import TodoStore

SERVER_NAME = "local-calendar"
SERVER_VERSION = "1.2.0"
PROTOCOL_VERSION = "2025-03-26"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DATA = BASE_DIR / "data" / "events.json"
DEFAULT_TODOS = BASE_DIR / "data" / "todos.json"

EVENT_FIELDS = ("title", "start", "end", "notes", "all_day", "repeat")
TODO_FIELDS = ("title", "notes", "due", "done")

EVENT_TOOLS = [
    {
        "name": "create_event",
        "description": "Create a calendar event. Times are local ISO values like 2026-12-21T14:00. Set all_day=true for whole-day events (start and end are dates). If end is omitted, the event lasts one hour (one day when all_day). repeat can be none, daily or weekly.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Event title."},
                "start": {"type": "string", "description": "Start as YYYY-MM-DDTHH:MM (or YYYY-MM-DD for all-day events)."},
                "end": {"type": "string", "description": "Optional end as YYYY-MM-DDTHH:MM (or YYYY-MM-DD for all-day events)."},
                "notes": {"type": "string", "description": "Optional notes."},
                "all_day": {"type": "boolean", "description": "Whole-day event. Default: false."},
                "repeat": {"type": "string", "enum": ["none", "daily", "weekly"], "description": "Repeat rule. Default: none."},
            },
            "required": ["title", "start"],
        },
    },
    {
        "name": "list_events",
        "description": "List events for one day or for a time range. Repeating events are expanded into occurrences. Give either date or both start and end.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "date": {"type": "string", "description": "Single day as YYYY-MM-DD."},
                "start": {"type": "string", "description": "Range start as YYYY-MM-DD or YYYY-MM-DDTHH:MM."},
                "end": {"type": "string", "description": "Range end as YYYY-MM-DD or YYYY-MM-DDTHH:MM. A date-only end includes that whole day."},
            },
        },
    },
    {
        "name": "update_event",
        "description": "Change an event. Only the given fields are changed. Changing a repeating event changes the whole series.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": "Event id."},
                "title": {"type": "string"},
                "start": {"type": "string"},
                "end": {"type": "string"},
                "notes": {"type": "string"},
                "all_day": {"type": "boolean"},
                "repeat": {"type": "string", "enum": ["none", "daily", "weekly"]},
            },
            "required": ["id"],
        },
    },
    {
        "name": "delete_event",
        "description": "Delete an event (the whole series when it repeats) by id.",
        "inputSchema": {
            "type": "object",
            "properties": {"id": {"type": "string", "description": "Event id."}},
            "required": ["id"],
        },
    },
    {
        "name": "upcoming_events",
        "description": "Find the next events from now (or from a given time). Repeating events are expanded.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "from_time": {"type": "string", "description": "Optional start as YYYY-MM-DDTHH:MM. Defaults to now."},
                "limit": {"type": "integer", "description": "Maximum number of events (1-100, default 10)."},
            },
        },
    },
    {
        "name": "search",
        "description": "Search events and to-dos by title and notes.",
        "inputSchema": {
            "type": "object",
            "properties": {"query": {"type": "string", "description": "Text to search for."}},
            "required": ["query"],
        },
    },
]

TODO_TOOLS = [
    {
        "name": "create_todo",
        "description": "Create a to-do. The due date is optional.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "To-do title."},
                "notes": {"type": "string", "description": "Optional notes."},
                "due": {"type": "string", "description": "Optional due date as YYYY-MM-DD."},
            },
            "required": ["title"],
        },
    },
    {
        "name": "list_todos",
        "description": "List to-dos. Filter by status: all, open or done.",
        "inputSchema": {
            "type": "object",
            "properties": {"status": {"type": "string", "enum": ["all", "open", "done"], "description": "Default: all."}},
        },
    },
    {
        "name": "complete_todo",
        "description": "Mark a to-do as done, or open again with done=false.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": "To-do id."},
                "done": {"type": "boolean", "description": "Default: true."},
            },
            "required": ["id"],
        },
    },
    {
        "name": "update_todo",
        "description": "Change a to-do. Only the given fields are changed.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": "To-do id."},
                "title": {"type": "string"},
                "notes": {"type": "string"},
                "due": {"type": "string", "description": "Due date as YYYY-MM-DD. An empty string clears it."},
                "done": {"type": "boolean"},
            },
            "required": ["id"],
        },
    },
    {
        "name": "delete_todo",
        "description": "Delete a to-do by id.",
        "inputSchema": {
            "type": "object",
            "properties": {"id": {"type": "string", "description": "To-do id."}},
            "required": ["id"],
        },
    },
]

TOOLS = EVENT_TOOLS + TODO_TOOLS


def pick_fields(data: dict, field_names: tuple[str, ...]) -> dict:
    return {key: data[key] for key in field_names if key in data}


def call_event_tool(store: CalendarStore, name: str, args: dict) -> object:
    if name == "create_event":
        return store.create_event(
            args.get("title", ""), args.get("start", ""), args.get("end"), args.get("notes", ""),
            bool(args.get("all_day", False)), args.get("repeat", "none"),
        )
    if name == "list_events":
        return store.list_events(date=args.get("date"), start=args.get("start"), end=args.get("end"))
    if name == "update_event":
        event_id = args.get("id", "")
        return store.update_event(event_id, **pick_fields(args, EVENT_FIELDS))
    if name == "delete_event":
        return store.delete_event(args.get("id", ""))
    if name == "upcoming_events":
        return store.upcoming_events(args.get("from_time"), args.get("limit", 10))
    raise CalendarError(f"Unknown tool: {name}")


def call_todo_tool(store: TodoStore, name: str, args: dict) -> object:
    if name == "create_todo":
        return store.create_todo(args.get("title", ""), args.get("notes", ""), args.get("due", ""))
    if name == "list_todos":
        return store.list_todos(args.get("status", "all"))
    if name == "complete_todo":
        return store.complete_todo(args.get("id", ""), args.get("done", True))
    if name == "update_todo":
        todo_id = args.get("id", "")
        return store.update_todo(todo_id, **pick_fields(args, TODO_FIELDS))
    if name == "delete_todo":
        return store.delete_todo(args.get("id", ""))
    raise CalendarError(f"Unknown tool: {name}")


def search_all(events: CalendarStore, todos: TodoStore, query: object) -> dict:
    if not isinstance(query, str) or not query.strip():
        return {"events": [], "todos": []}
    return {"events": events.search_events(query), "todos": todos.search_todos(query)}


def handle_rpc(events: CalendarStore, todos: TodoStore, request: dict) -> dict | None:
    """Handle one JSON-RPC message. Returns None for notifications."""
    request_id = request.get("id")
    method = request.get("method")
    if method is None:
        return None if "id" not in request else _error(request_id, -32600, "Invalid request.")
    if method.startswith("notifications/"):
        return None
    if method == "initialize":
        params = request.get("params") or {}
        result = {
            "protocolVersion": params.get("protocolVersion", PROTOCOL_VERSION),
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
        }
        return _result(request_id, result)
    if method == "ping":
        return _result(request_id, {})
    if method == "tools/list":
        return _result(request_id, {"tools": TOOLS})
    if method == "tools/call":
        params = request.get("params") or {}
        name = params.get("name", "")
        arguments = params.get("arguments") or {}
        try:
            if name == "search":
                payload: object = search_all(events, todos, arguments.get("query", ""))
            elif name.endswith("_todo") or name == "list_todos":
                payload = call_todo_tool(todos, name, arguments)
            else:
                payload = call_event_tool(events, name, arguments)
        except CalendarError as exc:
            return _result(request_id, {"content": [{"type": "text", "text": str(exc)}], "isError": True})
        return _result(request_id, {"content": [{"type": "text", "text": json.dumps(payload, indent=2, ensure_ascii=False)}]})
    return _error(request_id, -32601, f"Method not found: {method}")


def _result(request_id: object, result: object) -> dict:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _error(request_id: object, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def run_stdio(events: CalendarStore, todos: TodoStore) -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except json.JSONDecodeError:
            response = _error(None, -32700, "Parse error.")
        else:
            response = handle_rpc(events, todos, request) if isinstance(request, dict) else _error(None, -32600, "Invalid request.")
        if response is not None:
            sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
            sys.stdout.flush()


class CalendarHandler(BaseHTTPRequestHandler):
    store: CalendarStore
    todo_store: TodoStore
    ui_path = BASE_DIR / "ui.html"
    server_version = "LocalCalendar/1.2"

    def log_message(self, format: str, *args: object) -> None:
        if os.environ.get("CALENDAR_LOG"):
            super().log_message(format, *args)

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, payload: object) -> None:
        self._send(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _body_json(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{"
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise CalendarError("Request body must be valid JSON.") from exc
        if not isinstance(data, dict):
            raise CalendarError("Request body must be a JSON object.")
        return data

    def _error(self, exc: CalendarError) -> None:
        status = HTTPStatus.NOT_FOUND if "not found" in str(exc).lower() else HTTPStatus.BAD_REQUEST
        self._json(status, {"error": str(exc)})

    def do_GET(self) -> None:
        url = urlparse(self.path)
        query = {key: values[-1] for key, values in parse_qs(url.query).items()}
        try:
            if url.path == "/":
                self._send(HTTPStatus.OK, self.ui_path.read_bytes(), "text/html; charset=utf-8")
            elif url.path == "/api/events":
                if "upcoming" in query:
                    self._json(HTTPStatus.OK, self.store.upcoming_events(query.get("from"), query.get("upcoming", 10)))
                else:
                    self._json(HTTPStatus.OK, self.store.list_events(date=query.get("date"), start=query.get("start"), end=query.get("end")))
            elif url.path == "/api/todos":
                self._json(HTTPStatus.OK, self.todo_store.list_todos(query.get("status", "all")))
            elif url.path == "/api/search":
                self._json(HTTPStatus.OK, search_all(self.store, self.todo_store, query.get("q", "")))
            elif url.path == "/health":
                self._json(HTTPStatus.OK, {"status": "ok"})
            else:
                self._json(HTTPStatus.NOT_FOUND, {"error": "Not found."})
        except CalendarError as exc:
            self._error(exc)

    def do_POST(self) -> None:
        url = urlparse(self.path)
        try:
            if url.path == "/mcp":
                request = self._body_json()
                if isinstance(request, list):
                    responses = [r for r in (handle_rpc(self.store, self.todo_store, item) for item in request if isinstance(item, dict)) if r is not None]
                    if responses:
                        self._json(HTTPStatus.OK, responses)
                    else:
                        self._send(HTTPStatus.ACCEPTED, b"", "text/plain")
                else:
                    response = handle_rpc(self.store, self.todo_store, request)
                    if response is None:
                        self._send(HTTPStatus.ACCEPTED, b"", "text/plain")
                    else:
                        self._json(HTTPStatus.OK, response)
            elif url.path == "/api/events":
                data = self._body_json()
                event = self.store.create_event(
                    data.get("title", ""), data.get("start", ""), data.get("end"), data.get("notes", ""),
                    bool(data.get("all_day", False)), data.get("repeat", "none"),
                )
                self._json(HTTPStatus.CREATED, event)
            elif url.path == "/api/todos":
                data = self._body_json()
                todo = self.todo_store.create_todo(data.get("title", ""), data.get("notes", ""), data.get("due", ""))
                self._json(HTTPStatus.CREATED, todo)
            else:
                self._json(HTTPStatus.NOT_FOUND, {"error": "Not found."})
        except CalendarError as exc:
            self._error(exc)

    def do_PATCH(self) -> None:
        url = urlparse(self.path)
        try:
            if url.path.startswith("/api/events/"):
                event_id = url.path[len("/api/events/"):]
                data = self._body_json()
                self._json(HTTPStatus.OK, self.store.update_event(event_id, **pick_fields(data, EVENT_FIELDS)))
            elif url.path.startswith("/api/todos/"):
                todo_id = url.path[len("/api/todos/"):]
                data = self._body_json()
                self._json(HTTPStatus.OK, self.todo_store.update_todo(todo_id, **pick_fields(data, TODO_FIELDS)))
            else:
                self._json(HTTPStatus.NOT_FOUND, {"error": "Not found."})
        except CalendarError as exc:
            self._error(exc)

    def do_DELETE(self) -> None:
        url = urlparse(self.path)
        try:
            if url.path.startswith("/api/events/"):
                self._json(HTTPStatus.OK, self.store.delete_event(url.path[len("/api/events/"):]))
            elif url.path.startswith("/api/todos/"):
                self._json(HTTPStatus.OK, self.todo_store.delete_todo(url.path[len("/api/todos/"):]))
            else:
                self._json(HTTPStatus.NOT_FOUND, {"error": "Not found."})
        except CalendarError as exc:
            self._error(exc)


def make_http_server(events: CalendarStore, todos: TodoStore, port: int) -> ThreadingHTTPServer:
    handler = type("BoundCalendarHandler", (CalendarHandler,), {"store": events, "todo_store": todos})
    server = ThreadingHTTPServer((DEFAULT_HOST, port), handler)
    server.daemon_threads = True
    return server


def run_http(events: CalendarStore, todos: TodoStore, port: int) -> None:
    server = make_http_server(events, todos, port)
    print(f"Local calendar: http://{DEFAULT_HOST}:{port}/  (MCP: http://{DEFAULT_HOST}:{port}/mcp)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Local calendar and to-do MCP server.")
    parser.add_argument("--transport", choices=["stdio", "http"], default="stdio", help="Transport to use (default: stdio).")
    parser.add_argument("--http", action="store_true", help="Shortcut for --transport http (also serves the web UI).")
    parser.add_argument("--port", type=int, default=int(os.environ.get("CALENDAR_PORT", DEFAULT_PORT)))
    parser.add_argument("--data", default=os.environ.get("CALENDAR_DATA", str(DEFAULT_DATA)), help="Path to the events JSON file.")
    parser.add_argument("--todos", default=os.environ.get("CALENDAR_TODOS", ""), help="Path to the to-dos JSON file. Default: todos.json next to the events file.")
    args = parser.parse_args(argv)
    events = CalendarStore(args.data)
    todos_path = args.todos or Path(args.data).resolve().parent / DEFAULT_TODOS.name
    todos = TodoStore(todos_path)
    if args.http or args.transport == "http":
        try:
            run_http(events, todos, args.port)
        except OSError as exc:
            # A second copy exits quietly so double-click starts stay harmless.
            print(f"Cannot start HTTP server on {DEFAULT_HOST}:{args.port}: {exc}", file=sys.stderr)
            return 1
    else:
        run_stdio(events, todos)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
