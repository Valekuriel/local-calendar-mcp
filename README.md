# Local Calendar MCP Server

A small local calendar and to-do list. It runs as an MCP server (stdio and HTTP on `127.0.0.1`) and serves a dark, compact web page with month, week, day and to-do views. It needs only Python 3.10+ with the standard library. No dependencies.

## Files

| File | Purpose |
| --- | --- |
| `server.py` | MCP server (stdio and HTTP) and web UI server |
| `calendar_store.py` | JSON file storage for events, including all-day events and simple repeat rules |
| `todo_store.py` | JSON file storage for to-dos |
| `ui.html` | Web page with month, week, day and to-do views |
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

Freebuff Desktop keeps server definitions in `~/.agents/mcp.json` (on Windows: `C:\Users\<name>\.agents\mcp.json`). Approvals and connection state live in `~/.freebuff/mcp.json` and are managed by the app.

### Stdio (recommended for MCP)

The server is registered there as `local-calendar`:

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

If the entry is missing, add it in the app: open **Integrations** in the left rail (older builds: **Settings -> MCP**), choose **Custom**, enter the name, command `python`, the absolute path to `server.py` as the argument, and save. Then open **Review**, choose **Run it and show me its tools**, and allow the tools. The server shows as **Connected** after it starts.

Freebuff starts the server from your home folder, so the path in `args` must be absolute. If `python` is not found, use the full path to `python.exe`, for example `C:\\Users\\YOUR_USER\\AppData\\Local\\Programs\\Python\\Python312\\python.exe`.

### HTTP (optional)

Start the server with `start.vbs`, then add this entry under **Integrations -> Custom**:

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

An event has the fields `id`, `title`, `start`, `end`, `all_day`, `repeat` (`none`, `daily` or `weekly`), `notes`, `created_at` and `updated_at`. All-day events use dates (`2026-12-21`) for `start` and `end`. Repeating events are stored once and expanded into occurrences when listed. Changing or deleting a repeating event changes the whole series.

| Tool | Arguments | Result |
| --- | --- | --- |
| `create_event` | `title`, `start`, optional `end` (default start + 1 hour, or one day when `all_day`), optional `notes`, optional `all_day`, optional `repeat` | The new event with its `id` |
| `list_events` | `date`, or both `start` and `end` | Matching events and occurrences, sorted by start |
| `update_event` | `id`, plus any of `title`, `start`, `end`, `notes`, `all_day`, `repeat` | The changed event |
| `delete_event` | `id` | The deleted event |
| `upcoming_events` | optional `from_time` (default now), optional `limit` (1-100, default 10) | Next events and occurrences, sorted by start |
| `search` | `query` | Matching events and to-dos (title and notes) |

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

## Web UI

Open `http://127.0.0.1:8765/`. The page is dark gray and compact and works at phone width.

- **Header**: title, today's date, and a search box for events and to-dos. Click a result to edit an event or jump to a to-do.
- **Month**: week grid from Monday to Sunday. Today is marked. Events show as colored blocks; click a block to edit it, click a day to open the day view. Up to four blocks show per day, then "+N more".
- **Week**: seven day columns with hour rows and an all-day row. Events show as colored blocks; click a block to edit it.
- **Day**: one day with hour rows, all-day row and colored event blocks.
- **To-dos**: filter by All, Open or Done. Open and done to-dos are in separate lists. Tick a box to mark a to-do done or open again. Overdue open to-dos show a red "Overdue" label. Add with the form; edit or delete with the buttons on each row.

The event dialog edits title, all-day flag, repeat (none, daily, weekly), date, start, end and notes. An end time earlier than or equal to the start time ends on the next day. The to-do dialog edits title, due date, notes and done.

### Keyboard shortcuts

| Key | Action |
| --- | --- |
| `Left` / `Right` | Previous or next period (day, week or month) |
| `t` | Jump to today |
| `m` / `w` / `d` / `o` | Open Month, Week, Day or To-dos |
| `n` | New event (focus the to-do form in To-dos) |
| `/` | Focus the search box |
| `Esc` | Close a dialog or the search results |

## REST API

All endpoints are on `127.0.0.1`.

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
| `GET /api/search?q=...` | Search events and to-dos; returns `{"events": [...], "todos": [...]}` |
| `GET /health` | Health check |

## Tests

```bat
python -m unittest discover -s tests -v
```

The tests are headless. They cover both stores, all-day events, daily and weekly repeat, search, the stdio MCP handshake and tool calls, the HTTP MCP endpoint, the REST API, and the web page.
