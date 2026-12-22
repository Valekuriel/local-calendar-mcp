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
SERVER_VERSION = "1.4.0"
PROTOCOL_VERSION = "2025-03-26"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DATA = BASE_DIR / "data" / "events.json"
DEFAULT_TODOS = BASE_DIR / "data" / "todos.json"

EVENT_FIELDS = ("title", "start", "end", "notes", "all_day", "repeat", "repeat_until", "byday")
TODO_FIELDS = ("title", "notes", "due", "done")
TODO_TOOL_NAMES = ("create_todo", "list_todos", "complete_todo", "update_todo", "delete_todo")
DATA_TOOL_NAMES = ("export_data", "import_data")
EVENT_TOOL_NAMES = (
    "create_event", "list_events", "update_event", "delete_event", "upcoming_events",
    "find_free_slots", "move_event", "end_series",
)

EVENT_TOOLS = [
    {
        "name": "create_event",
        "description": "Create a calendar event. Times are local ISO values like 2026-12-21T14:00. Set all_day=true for whole-day events (start and end are dates). If end is omitted, the event lasts one hour (one day when all_day). repeat can be none, daily or weekly. For weekly, byday lists the weekdays and repeat_until sets the last day.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Event title."},
                "start": {"type": "string", "description": "Start as YYYY-MM-DDTHH:MM (or YYYY-MM-DD for all-day events)."},
                "end": {"type": "string", "description": "Optional end as YYYY-MM-DDTHH:MM (or YYYY-MM-DD for all-day events)."},
                "notes": {"type": "string", "description": "Optional notes."},
                "all_day": {"type": "boolean", "description": "Whole-day event. Default: false."},
                "repeat": {"type": "string", "enum": ["none", "daily", "weekly"], "description": "Repeat rule. Default: none."},
                "repeat_until": {"type": "string", "description": "Optional last day of a repeat series as YYYY-MM-DD (inclusive)."},
                "byday": {"type": "array", "items": {"type": "string", "enum": ["MO", "TU", "WE", "TH", "FR", "SA", "SU"]}, "description": "Optional weekdays for a weekly repeat, for example [\"MO\", \"TU\", \"WE\", \"TH\", \"FR\"]. Default: the weekday of start."},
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
        "description": "Change an event. Only the given fields are changed. Changing a repeating event changes the whole series, or only one occurrence when occurrence is given (that day becomes a separate event).",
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
                "repeat_until": {"type": "string", "description": "Last day of the series as YYYY-MM-DD. An empty string clears it."},
                "byday": {"type": "array", "items": {"type": "string", "enum": ["MO", "TU", "WE", "TH", "FR", "SA", "SU"]}, "description": "Weekdays for a weekly repeat. An empty list uses the weekday of start."},
                "occurrence": {"type": "string", "description": "Optional occurrence date YYYY-MM-DD for a repeating event. Changes only that occurrence."},
            },
            "required": ["id"],
        },
    },
    {
        "name": "delete_event",
        "description": "Delete an event by id. For a repeating event the whole series is deleted, or only one occurrence when occurrence is given.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": "Event id."},
                "occurrence": {"type": "string", "description": "Optional occurrence date YYYY-MM-DD for a repeating event."},
            },
            "required": ["id"],
        },
    },
    {
        "name": "find_free_slots",
        "description": "Find free time gaps between timed events in a date range, inside a daily time window. All-day events are ignored.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "start": {"type": "string", "description": "Range start as YYYY-MM-DD or YYYY-MM-DDTHH:MM."},
                "end": {"type": "string", "description": "Range end as YYYY-MM-DD or YYYY-MM-DDTHH:MM. A date-only end includes that whole day."},
                "min_minutes": {"type": "integer", "description": "Shortest gap in minutes (default 30)."},
                "day_start": {"type": "string", "description": "Start of the daily window as HH:MM (default 08:00)."},
                "day_end": {"type": "string", "description": "End of the daily window as HH:MM (default 22:00)."},
            },
            "required": ["start", "end"],
        },
    },
    {
        "name": "move_event",
        "description": "Move an event to a new start time or date and keep its duration. For a repeating event the whole series moves, or only one occurrence when occurrence is given.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": "Event id."},
                "start": {"type": "string", "description": "New start as YYYY-MM-DDTHH:MM (or YYYY-MM-DD for all-day events)."},
                "occurrence": {"type": "string", "description": "Optional occurrence date YYYY-MM-DD for a repeating event."},
            },
            "required": ["id", "start"],
        },
    },
    {
        "name": "end_series",
        "description": "Stop a repeating event. With last_date the series ends on that day (inclusive). Without last_date the repeat stops and only the first event stays.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {"type": "string", "description": "Event id."},
                "last_date": {"type": "string", "description": "Optional last day of the series as YYYY-MM-DD."},
            },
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

DATA_TOOLS = [
    {
        "name": "export_data",
        "description": "Export all stored events and to-dos as JSON. Import it again with import_data.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "import_data",
        "description": "Import events and/or to-dos from export_data output. mode 'merge' (default) adds items with new ids only; mode 'replace' replaces the whole list of the given kind. Validate the data before replacing.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "events": {"type": "array", "items": {"type": "object"}, "description": "Events to import."},
                "todos": {"type": "array", "items": {"type": "object"}, "description": "To-dos to import."},
                "mode": {"type": "string", "enum": ["merge", "replace"], "description": "Default: merge."},
            },
        },
    },
]

TOOLS = EVENT_TOOLS + TODO_TOOLS + DATA_TOOLS


def pick_fields(data: dict, field_names: tuple[str, ...]) -> dict:
    return {key: data[key] for key in field_names if key in data}


def call_event_tool(store: CalendarStore, name: str, args: dict) -> object:
    if name == "create_event":
        return store.create_event(
            args.get("title", ""), args.get("start", ""), args.get("end"), args.get("notes", ""),
            bool(args.get("all_day", False)), args.get("repeat", "none"), args.get("repeat_until", ""),
            args.get("byday"),
        )
    if name == "list_events":
        return store.list_events(date=args.get("date"), start=args.get("start"), end=args.get("end"))
    if name == "update_event":
        event_id = args.get("id", "")
        return store.update_event(event_id, occurrence=args.get("occurrence") or None, **pick_fields(args, EVENT_FIELDS))
    if name == "delete_event":
        return store.delete_event(args.get("id", ""), occurrence=args.get("occurrence") or None)
    if name == "upcoming_events":
        return store.upcoming_events(args.get("from_time"), args.get("limit", 10))
    if name == "find_free_slots":
        return store.free_slots(
            args.get("start", ""), args.get("end", ""), args.get("min_minutes", 30),
            args.get("day_start", "08:00"), args.get("day_end", "22:00"),
        )
    if name == "move_event":
        return store.move_event(args.get("id", ""), args.get("start", ""), occurrence=args.get("occurrence") or None)
    if name == "end_series":
        return store.end_series(args.get("id", ""), args.get("last_date", ""))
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


def export_all(events: CalendarStore, todos: TodoStore) -> dict:
    event_list = events.all_events()
    todo_list = todos.all_todos()
    return {"events": event_list, "todos": todo_list, "counts": {"events": len(event_list), "todos": len(todo_list)}}


def import_all(events: CalendarStore, todos: TodoStore, args: dict) -> dict:
    mode = (args.get("mode") or "merge").strip().lower()
    if mode not in ("merge", "replace"):
        raise CalendarError("Field 'mode' must be 'merge' or 'replace'.")
    if "events" not in args and "todos" not in args:
        raise CalendarError("Give 'events' and/or 'todos' to import.")
    replace = mode == "replace"
    result: dict = {"mode": mode}
    if "events" in args:
        result["events"] = events.import_events(args["events"], replace=replace)
    if "todos" in args:
        result["todos"] = todos.import_todos(args["todos"], replace=replace)
    return result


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
            elif name in TODO_TOOL_NAMES:
                payload = call_todo_tool(todos, name, arguments)
            elif name == "export_data":
                payload = export_all(events, todos)
            elif name == "import_data":
                payload = import_all(events, todos, arguments)
            elif name in EVENT_TOOL_NAMES:
                payload = call_event_tool(events, name, arguments)
            else:
                raise CalendarError(f"Unknown tool: {name}")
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
    server_version = "LocalCalendar/1.4"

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
            elif url.path == "/api/free-slots":
                self._json(HTTPStatus.OK, self.store.free_slots(
                    query.get("start", ""), query.get("end", ""), query.get("min_minutes", 30),
                    query.get("day_start", "08:00"), query.get("day_end", "22:00"),
                ))
            elif url.path == "/api/export":
                self._json(HTTPStatus.OK, export_all(self.store, self.todo_store))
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
                    bool(data.get("all_day", False)), data.get("repeat", "none"), data.get("repeat_until", ""),
                    data.get("byday"),
                )
                self._json(HTTPStatus.CREATED, event)
            elif url.path == "/api/todos":
                data = self._body_json()
                todo = self.todo_store.create_todo(data.get("title", ""), data.get("notes", ""), data.get("due", ""))
                self._json(HTTPStatus.CREATED, todo)
            elif url.path == "/api/import":
                self._json(HTTPStatus.OK, import_all(self.store, self.todo_store, self._body_json()))
            else:
                self._json(HTTPStatus.NOT_FOUND, {"error": "Not found."})
        except CalendarError as exc:
            self._error(exc)

    def do_PATCH(self) -> None:
        url = urlparse(self.path)
        query = {key: values[-1] for key, values in parse_qs(url.query).items()}
        try:
            if url.path.startswith("/api/events/"):
                event_id = url.path[len("/api/events/"):]
                data = self._body_json()
                self._json(HTTPStatus.OK, self.store.update_event(
                    event_id, occurrence=query.get("occurrence") or None, **pick_fields(data, EVENT_FIELDS),
                ))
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
        query = {key: values[-1] for key, values in parse_qs(url.query).items()}
        try:
            if url.path.startswith("/api/events/"):
                self._json(HTTPStatus.OK, self.store.delete_event(
                    url.path[len("/api/events/"):], occurrence=query.get("occurrence") or None,
                ))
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
