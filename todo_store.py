"""JSON file storage for to-dos. Standard library only."""

from __future__ import annotations

import json
import os
import tempfile
import threading
import uuid
from datetime import datetime
from pathlib import Path

from calendar_store import CalendarError, clean_bool, clean_text, format_time

DATE_ONLY = "%Y-%m-%d"


def clean_due(value: object) -> str:
    """Validate an optional due date (YYYY-MM-DD). An empty value clears it."""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise CalendarError("Field 'due' must be a string in the form YYYY-MM-DD.")
    text = value.strip()
    if not text:
        return ""
    try:
        datetime.strptime(text, DATE_ONLY)
    except ValueError as exc:
        raise CalendarError(f"Invalid due date: {value!r}. Use YYYY-MM-DD.") from exc
    return text


class TodoStore:
    """Stores to-dos in one JSON file. Every operation reloads the file."""

    def __init__(self, data_path: str | os.PathLike[str]) -> None:
        self.path = Path(data_path)
        self._lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            self._save([])

    def _load(self) -> list[dict]:
        try:
            with self.path.open("r", encoding="utf-8") as handle:
                data = json.load(handle)
        except FileNotFoundError:
            return []
        except (json.JSONDecodeError, OSError) as exc:
            raise CalendarError(f"Cannot read data file: {exc}") from exc
        if isinstance(data, dict):
            data = data.get("todos", [])
        if not isinstance(data, list):
            raise CalendarError("Data file must contain a list of to-dos.")
        return [item for item in data if isinstance(item, dict) and "id" in item]

    def _save(self, todos: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=self.path.parent, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(todos, handle, indent=2, ensure_ascii=False)
                handle.write("\n")
            os.replace(tmp_name, self.path)
        except Exception:
            if os.path.exists(tmp_name):
                os.remove(tmp_name)
            raise

    @staticmethod
    def _find(todos: list[dict], todo_id: str) -> dict:
        for todo in todos:
            if todo["id"] == todo_id:
                return todo
        raise CalendarError(f"To-do not found: {todo_id}")

    @staticmethod
    def _sorted(todos: list[dict]) -> list[dict]:
        return sorted(todos, key=lambda item: (item.get("due") or "9999-12-31", item.get("created", ""), item["title"]))

    def create_todo(self, title: str, notes: str = "", due: str = "") -> dict:
        title = clean_text(title, "title", required=True)
        with self._lock:
            todos = self._load()
            ids = {todo["id"] for todo in todos}
            todo_id = uuid.uuid4().hex[:8]
            while todo_id in ids:
                todo_id = uuid.uuid4().hex[:8]
            todo = {
                "id": todo_id,
                "title": title,
                "notes": clean_text(notes, "notes"),
                "due": clean_due(due),
                "done": False,
                "created": format_time(datetime.now()),
            }
            todos.append(todo)
            self._save(todos)
        return todo

    def list_todos(self, status: str = "all") -> list[dict]:
        status = (status or "all").strip().lower()
        if status not in ("all", "open", "done"):
            raise CalendarError("Field 'status' must be 'all', 'open' or 'done'.")
        with self._lock:
            todos = self._load()
        if status == "open":
            todos = [todo for todo in todos if not todo.get("done")]
        elif status == "done":
            todos = [todo for todo in todos if todo.get("done")]
        return self._sorted(todos)

    def search_todos(self, query: str) -> list[dict]:
        needle = clean_text(query, "query").lower()
        if not needle:
            return []
        with self._lock:
            todos = self._load()
        matches = [
            todo for todo in todos
            if needle in todo.get("title", "").lower() or needle in todo.get("notes", "").lower()
        ]
        return self._sorted(matches)

    def update_todo(self, todo_id: str, **changes: object) -> dict:
        if not todo_id:
            raise CalendarError("Field 'id' is required.")
        with self._lock:
            todos = self._load()
            todo = self._find(todos, todo_id)
            if "title" in changes and changes["title"] is not None:
                todo["title"] = clean_text(changes["title"], "title", required=True)
            if "notes" in changes and changes["notes"] is not None:
                todo["notes"] = clean_text(changes["notes"], "notes")
            if "due" in changes:
                todo["due"] = clean_due(changes["due"])
            if "done" in changes and changes["done"] is not None:
                todo["done"] = clean_bool(changes["done"], "done")
            self._save(todos)
        return todo

    def complete_todo(self, todo_id: str, done: bool = True) -> dict:
        if not todo_id:
            raise CalendarError("Field 'id' is required.")
        return self.update_todo(todo_id, done=clean_bool(done, "done"))

    def delete_todo(self, todo_id: str) -> dict:
        if not todo_id:
            raise CalendarError("Field 'id' is required.")
        with self._lock:
            todos = self._load()
            todo = self._find(todos, todo_id)
            todos.remove(todo)
            self._save(todos)
        return todo

    def all_todos(self) -> list[dict]:
        with self._lock:
            return self._load()

    def import_todos(self, items: object, replace: bool = False) -> dict:
        """Import stored to-do objects. In merge mode only to-dos with new ids are added."""
        if not isinstance(items, list):
            raise CalendarError("Field 'todos' must be a list.")
        cleaned: list[dict] = []
        for index, item in enumerate(items):
            if not isinstance(item, dict):
                raise CalendarError(f"To-do {index} must be an object.")
            cleaned.append({
                "id": clean_text(item.get("id"), "id", required=True),
                "title": clean_text(item.get("title"), "title", required=True),
                "notes": clean_text(item.get("notes"), "notes"),
                "due": clean_due(item.get("due")),
                "done": bool(item.get("done", False)),
                "created": clean_text(item.get("created"), "created"),
            })
        with self._lock:
            todos = [] if replace else self._load()
            existing = {todo["id"] for todo in todos}
            added = 0
            for todo in cleaned:
                if todo["id"] in existing:
                    continue
                todos.append(todo)
                existing.add(todo["id"])
                added += 1
            self._save(todos)
        return {"added": added, "total": len(todos), "replaced": replace}
