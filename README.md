# Local Calendar MCP Server

A small local calendar and to-do list. It runs as an MCP server (stdio and HTTP on `127.0.0.1`) and serves a flat, dense web page in warm dark gray with amber accents, with month, week, day and to-do views. A small desktop launcher opens the same page in its own window. It needs only Python 3.10+ with the standard library. No dependencies.

## Files

| File | Purpose |
| --- | --- |
| `server.py` | MCP server (stdio and HTTP) and web UI server |
| `calendar_store.py` | JSON file storage for events, including all-day events and simple repeat rules |
| `todo_store.py` | JSON file storage for to-dos |
| `ui.html` | Web page with month, week, day and to-do views |
| `desktop.py` | Desktop launcher: starts the server if needed and opens the UI in its own window |
| `start.vbs` / `start.bat` | Start the server in the background and open the desktop window (no console window) |
| `tests/test_calendar.py` | Headless tests |
| `data/events.json` | Your events (created on first start, ignored by git) |
| `data/todos.json` | Your to-dos (tracked in git) |

## Start the server

### Option A: Double-click

Double-click `start.vbs`. The HTTP server starts hidden on `http://127.0.0.1:8765/` if it is not running yet, and the desktop window opens on the same page. The window is a frameless Microsoft Edge app window (`--app` mode, no Electron); if Edge is missing, the default browser opens instead. Closing the window does not stop the server. The web page is at `http://127.0.0.1:8765/` and the MCP endpoint is at `http://127.0.0.1:8765/mcp`.

`start.bat` does the same from a command line. To start only the server without a window, run `python server.py --http` (see below).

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

An event has the fields `id`, `title`, `start`, `end`, `all_day`, `repeat` (`none`, `daily` or `weekly`), `repeat_until` (optional last day of the series), `byday` (optional weekdays for a weekly repeat, for example `["MO", "TU", "WE", "TH", "FR"]`), `exdates` (skipped occurrence days), `notes`, `created_at` and `updated_at`. All-day events use dates (`2026-12-21`) for `start` and `end`; a multi-day all-day event has an inclusive `end` date. Repeating events are stored once and expanded into occurrences when listed. A weekly event without `byday` repeats on the weekday of its `start` date. Occurrences carry `occurrence_date`, `series_start` and `series_end`.

Changing or deleting a repeating event changes the whole series by default. Give `occurrence` (a date `YYYY-MM-DD` from the series) to change or delete only that occurrence. A changed single occurrence becomes its own event and leaves the series; the series skips that day.

| Tool | Arguments | Result |
| --- | --- | --- |
| `create_event` | `title`, `start`, optional `end` (default start + 1 hour, or one day when `all_day`), optional `notes`, optional `all_day`, optional `repeat`, optional `repeat_until`, optional `byday` | The new event with its `id` |
| `list_events` | `date`, or both `start` and `end` | Matching events and occurrences, sorted by start |
| `update_event` | `id`, plus any of `title`, `start`, `end`, `notes`, `all_day`, `repeat`, `repeat_until`, `byday`, `occurrence` | The changed event |
| `delete_event` | `id`, optional `occurrence` | The changed series or deleted event |
| `upcoming_events` | optional `from_time` (default now), optional `limit` (1-100, default 10) | Next events and occurrences, sorted by start |
| `search` | `query` | Matching events and to-dos (title and notes) |
| `find_free_slots` | `start`, `end`, optional `min_minutes` (default 30), optional `day_start` (default `08:00`), optional `day_end` (default `22:00`) | Free gaps between timed events with `start`, `end` and `minutes`. All-day events are ignored |
| `move_event` | `id`, `start`, optional `occurrence` | The moved event. The duration stays the same; for all-day events `start` is a date |
| `end_series` | `id`, optional `last_date` | The changed event. With `last_date` the series ends on that day; without it the repeat stops and the first event stays |

### To-dos

A to-do has the fields `id`, `title`, `notes`, `due` (optional date `YYYY-MM-DD`), `done` and `created`.

| Tool | Arguments | Result |
| --- | --- | --- |
| `create_todo` | `title`, optional `notes`, optional `due` | The new to-do with its `id` |
| `list_todos` | optional `status`: `all`, `open`, `done` (default `all`) | Matching to-dos, sorted by due date |
| `complete_todo` | `id`, optional `done` (default `true`) | The to-do, marked done or open again |
| `update_todo` | `id`, plus any of `title`, `notes`, `due`, `done` | The changed to-do |
| `delete_todo` | `id` | The deleted to-do |

### Data

| Tool | Arguments | Result |
| --- | --- | --- |
| `export_data` | none | `{"events": [...], "todos": [...], "counts": {...}}` |
| `import_data` | `events` and/or `todos`, optional `mode` (`merge` or `replace`, default `merge`) | `{"mode": ..., "events": {"added", "total", "replaced"}, ...}` |

`merge` adds only items with ids that are not there yet. `replace` replaces the whole list of the given kind; check your data first, because it removes anything not in the import. Each save is atomic.

Events are stored in `data/events.json` and to-dos in `data/todos.json`, each as a JSON list. Each save writes a temporary file first and then replaces the data file, so a crash cannot leave a half-written file.

## Web UI

Open `http://127.0.0.1:8765/`. The page is warm dark gray (`#1c1b19` / `#232120`) with amber accents (`#d9a441`), flat and square, and works at phone width.

- **Header**: title, today's date, view tabs, period navigation, a search box for events and to-dos (results open as an overlay), and "+ Event". Click a result to edit an event or jump to a to-do.
- **Month**: week grid from Monday to Sunday with week numbers. Today is marked. Events show as colored blocks; click a block to edit it, click a day to open the day view, double-click a day for a new event on that day. Up to three blocks show per day (two at phone width), then "+N more".
- **Week**: seven day columns with hour rows, a sticky day header and all-day row, and colored event blocks. Click a block to edit it; double-click an empty column for a new event.
- **Day**: one day with hour rows, all-day row and colored event blocks.
- **To-dos**: filter by All, Open or Done. Open and done to-dos are in separate lists. Tick a box to mark a to-do done or open again. Overdue open to-dos show a red "Overdue" label. Add with the form; edit or delete with the buttons on each row.

The event dialog edits title, all-day flag (with inclusive end date for multi-day events), repeat (none, daily, weekly), the weekdays of a weekly repeat, optional end date, date, start, end and notes. For a repeating event you choose whether a change or delete applies to the whole series or only this occurrence. An end time earlier than or equal to the start time ends on the next day. The to-do dialog edits title, due date, notes and done.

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
| `PATCH /api/events/<id>` | Change an event (add `?occurrence=YYYY-MM-DD` for one occurrence) |
| `DELETE /api/events/<id>` | Delete an event (add `?occurrence=YYYY-MM-DD` for one occurrence) |
| `GET /api/todos?status=all\|open\|done` | List to-dos |
| `POST /api/todos` | Create a to-do |
| `PATCH /api/todos/<id>` | Change a to-do, for example `{"done": true}` |
| `DELETE /api/todos/<id>` | Delete a to-do |
| `GET /api/search?q=...` | Search events and to-dos; returns `{"events": [...], "todos": [...]}` |
| `GET /api/free-slots?start=...&end=...&min_minutes=30&day_start=08:00&day_end=22:00` | Free time gaps |
| `GET /api/export` | All events and to-dos as JSON |
| `POST /api/import` | Import with the same body as `import_data` |
| `GET /health` | Health check |

## Tests

```bat
python -m unittest discover -s tests -v
```

The tests are headless. They cover both stores, all-day and multi-day events, daily and weekly repeat with weekday lists and series end, single-occurrence edit and delete, moving events, free slots, export and import, search, the stdio MCP handshake and tool calls, the HTTP MCP endpoint, the REST API, and the web page.
