# Local Calendar MCP Server

A small local calendar and to-do list. It runs as an MCP server (stdio and HTTP on `127.0.0.1`) and serves a simple web page with a day view and a to-do view. It needs only Python 3.10+ with the standard library. No dependencies.

## Files

| File | Purpose |
| --- | --- |
| `server.py` | MCP server (stdio and HTTP) and web UI server |
| `calendar_store.py` | JSON file storage for events |
| `todo_store.py` | JSON file storage for to-dos |
| `ui.html` | Web page with the day view and the to-do tab |
| `start.vbs` / `start.bat` | Start the HTTP server in the background (no console window) |
| `tests/test_calendar.py` | Headless tests |
| `data/events.json` | Your events (created on first start, ignored by git) |
| `data/todos.json` | Your to-dos (tracked in git) |

## Start the server

### Option A: Double-click

Double-click `start.vbs`. The HTTP server starts hidden on `http://127.0.0.1:8765/`. The web page is at `http://127.0.0.1:8765/` and the MCP endpoint is at `http://127.0.0.1:8765/mcp`.

`start.bat` does the same from a command line.

The server listens only on `127.0.0.1`, so Windows does not show a firewall warning. If it is already running, a second start exits quietly.

### Option B: Command line

```bat
python server.py --http
```

Other options:

```bat
python server.py                  :: stdio MCP server (used by Freebuff)
python server.py --http --port 8765
python server.py --data C:\path\to\events.json --todos C:\path\to\todos.json
```

Environment variables: `CALENDAR_PORT` (default `8765`), `CALENDAR_DATA` (default `data/events.json` in this folder), `CALENDAR_TODOS` (default `todos.json` next to the events file), `CALENDAR_LOG=1` (print HTTP access logs).

### Run it at login (optional)

Press `Win+R`, enter `shell:startup`, and put a shortcut to `start.vbs` in that folder.

## Add it in Freebuff Desktop

### Stdio (recommended for MCP)

1. Open **Settings**, choose **MCP**, then **Add server** (older builds: **Integrations -> Custom**).
2. Paste this JSON. Replace `YOUR_USER` with your Windows user name, or use the full path to the project folder:

```json
{
  "mcpServers": {
    "local-calendar": {
      "command": "python",
      "args": ["C:\\Users\\YOUR_USER\\Documents\\Freebuff\\buffy-calendar\\server.py"]
    }
  }
}
```

3. Choose **Review**, then **Run it and show me its tools**, then allow the tools.
4. The server shows as **Connected** after it starts.

Freebuff starts the server from your home folder, so the path in `args` must be absolute. If `python` is not found, use the full path to `python.exe`, for example `C:\\Users\\YOUR_USER\\AppData\\Local\\Programs\\Python\\Python312\\python.exe`.

### HTTP (optional)

Start the server with `start.vbs`, then add this entry under **Settings -> MCP -> Add server**:

```json
{
  "mcpServers": {
    "local-calendar-http": {
      "url": "http://127.0.0.1:8765/mcp"
    }
  }
}
```

## MCP tools

Event times are local ISO values like `2026-12-21T14:00`. A date alone (`2026-12-21`) means the whole day.

### Events

| Tool | Arguments | Result |
| --- | --- | --- |
| `create_event` | `title`, `start`, optional `end` (default start + 1 hour), optional `notes` | The new event with its `id` |
| `list_events` | `date`, or both `start` and `end` | Matching events, sorted by start |
| `update_event` | `id`, plus any of `title`, `start`, `end`, `notes` | The changed event |
| `delete_event` | `id` | The deleted event |
| `upcoming_events` | optional `from_time` (default now), optional `limit` (1-100, default 10) | Next events, sorted by start |

### To-dos

A to-do has the fields `id`, `title`, `notes`, `due` (optional date `YYYY-MM-DD`), `done` and `created`.

| Tool | Arguments | Result |
| --- | --- | --- |
| `create_todo` | `title`, optional `notes`, optional `due` | The new to-do with its `id` |
| `list_todos` | optional `status`: `all`, `open`, `done` (default `all`) | Matching to-dos, sorted by due date |
| `complete_todo` | `id`, optional `done` (default `true`) | The to-do, marked done or open again |
| `update_todo` | `id`, plus any of `title`, `notes`, `due`, `done` | The changed to-do |
| `delete_todo` | `id` | The deleted to-do |

Events are stored in `data/events.json` and to-dos in `data/todos.json`, each as a JSON list. Each save writes a temporary file first and then replaces the data file, so a crash cannot leave a half-written file.

## Web UI and REST API

Open `http://127.0.0.1:8765/`.

- **Day** tab: one day at a time. Use the arrows to change the day, add events with the form, edit an event with **Edit** (title, times, notes), and delete events with the `x` button.
- **To-dos** tab: open and done to-dos in separate lists. Tick the box to mark a to-do done or open again. Add a to-do with the form and delete one with the `x` button.

The page uses these endpoints on `127.0.0.1`:

| Method and path | Purpose |
| --- | --- |
| `GET /api/events?date=YYYY-MM-DD` | Events of one day |
| `GET /api/events?start=...&end=...` | Events in a range |
| `GET /api/events?upcoming=10` | Next events |
| `POST /api/events` | Create an event (JSON body like the MCP tool arguments) |
| `PATCH /api/events/<id>` | Change an event |
| `DELETE /api/events/<id>` | Delete an event |
| `GET /api/todos?status=all\|open\|done` | List to-dos |
| `POST /api/todos` | Create a to-do |
| `PATCH /api/todos/<id>` | Change a to-do, for example `{"done": true}` |
| `DELETE /api/todos/<id>` | Delete a to-do |
| `GET /health` | Health check |

## Tests

```bat
python -m unittest discover -s tests -v
```

The tests are headless. They cover both stores, the stdio MCP handshake and tool calls for events and to-dos, the HTTP MCP endpoint, the REST API, and the web page.
