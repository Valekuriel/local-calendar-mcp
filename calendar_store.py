"""JSON file storage for calendar events. Standard library only."""

from __future__ import annotations

import json
import os
import tempfile
import threading
import uuid
from datetime import datetime, timedelta
from pathlib import Path

MINUTE = "%Y-%m-%dT%H:%M"
DATE_ONLY = "%Y-%m-%d"


class CalendarError(ValueError):
    """Raised for invalid input or a missing event."""


def parse_time(value: str, *, is_end: bool = False) -> datetime:
    """Parse a date or local datetime string into a datetime."""
    if not isinstance(value, str) or not value.strip():
        raise CalendarError("Time value must be a non-empty string.")
    text = value.strip()
    try:
        if len(text) == 10:
            day = datetime.strptime(text, DATE_ONLY)
            return day + timedelta(days=1) if is_end else day
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise CalendarError(f"Invalid time value: {value!r}") from exc
    if parsed.tzinfo is not None:
        parsed = parsed.replace(tzinfo=None)
    return parsed


def format_time(value: datetime) -> str:
    return value.strftime(MINUTE)


def clean_text(value: object, field: str, *, required: bool = False) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise CalendarError(f"Field {field!r} must be a string.")
    text = value.strip()
    if required and not text:
        raise CalendarError(f"Field {field!r} is required.")
    return text


class CalendarStore:
    """Stores events in one JSON file. Every operation reloads the file."""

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
            data = data.get("events", [])
        if not isinstance(data, list):
            raise CalendarError("Data file must contain a list of events.")
        return [item for item in data if isinstance(item, dict) and "id" in item]

    def _save(self, events: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=self.path.parent, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(events, handle, indent=2, ensure_ascii=False)
                handle.write("\n")
            os.replace(tmp_name, self.path)
        except Exception:
            if os.path.exists(tmp_name):
                os.remove(tmp_name)
            raise

    @staticmethod
    def _find(events: list[dict], event_id: str) -> dict:
        for event in events:
            if event["id"] == event_id:
                return event
        raise CalendarError(f"Event not found: {event_id}")

    @staticmethod
    def _sorted(events: list[dict]) -> list[dict]:
        return sorted(events, key=lambda item: (item["start"], item["end"], item["title"]))

    def create_event(self, title: str, start: str, end: str | None = None, notes: str = "") -> dict:
        title = clean_text(title, "title", required=True)
        start_dt = parse_time(start)
        end_dt = parse_time(end, is_end=True) if end else start_dt + timedelta(hours=1)
        if end_dt <= start_dt:
            raise CalendarError("The end time must be after the start time.")
        with self._lock:
            events = self._load()
            ids = {event["id"] for event in events}
            event_id = uuid.uuid4().hex[:8]
            while event_id in ids:
                event_id = uuid.uuid4().hex[:8]
            now = format_time(datetime.now())
            event = {
                "id": event_id,
                "title": title,
                "start": format_time(start_dt),
                "end": format_time(end_dt),
                "notes": clean_text(notes, "notes"),
                "created_at": now,
                "updated_at": now,
            }
            events.append(event)
            self._save(events)
        return event

    def list_events(self, date: str | None = None, start: str | None = None, end: str | None = None) -> list[dict]:
        if date:
            start_dt = parse_time(date)
            end_dt = start_dt + timedelta(days=1)
        elif start and end:
            start_dt = parse_time(start)
            end_dt = parse_time(end, is_end=True)
        else:
            raise CalendarError("Give either 'date' or both 'start' and 'end'.")
        if end_dt <= start_dt:
            raise CalendarError("The end of the range must be after its start.")
        with self._lock:
            events = self._load()
        result = []
        for event in events:
            event_start = parse_time(event["start"])
            event_end = parse_time(event["end"])
            if event_start < end_dt and event_end > start_dt:
                result.append(event)
        return self._sorted(result)

    def upcoming_events(self, from_time: str | None = None, limit: int = 10) -> list[dict]:
        now = parse_time(from_time) if from_time else datetime.now().replace(second=0, microsecond=0)
        try:
            limit = int(limit)
        except (TypeError, ValueError) as exc:
            raise CalendarError("Field 'limit' must be a number.") from exc
        limit = max(1, min(limit, 100))
        with self._lock:
            events = self._load()
        result = [event for event in events if parse_time(event["end"]) >= now]
        return self._sorted(result)[:limit]

    def update_event(self, event_id: str, **changes: object) -> dict:
        if not event_id:
            raise CalendarError("Field 'id' is required.")
        with self._lock:
            events = self._load()
            event = self._find(events, event_id)
            if "title" in changes and changes["title"] is not None:
                event["title"] = clean_text(changes["title"], "title", required=True)
            if "notes" in changes and changes["notes"] is not None:
                event["notes"] = clean_text(changes["notes"], "notes")
            start_dt = parse_time(changes["start"]) if changes.get("start") else parse_time(event["start"])
            end_dt = parse_time(changes["end"], is_end=True) if changes.get("end") else parse_time(event["end"])
            if end_dt <= start_dt:
                raise CalendarError("The end time must be after the start time.")
            event["start"] = format_time(start_dt)
            event["end"] = format_time(end_dt)
            event["updated_at"] = format_time(datetime.now())
            self._save(events)
        return event

    def delete_event(self, event_id: str) -> dict:
        if not event_id:
            raise CalendarError("Field 'id' is required.")
        with self._lock:
            events = self._load()
            event = self._find(events, event_id)
            events.remove(event)
            self._save(events)
        return event
