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
REPEAT_VALUES = ("none", "daily", "weekly")
MAX_OCCURRENCES = 1000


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


def parse_date(value: object, field: str = "date") -> datetime:
    """Parse a date string (YYYY-MM-DD) as midnight. An ISO datetime uses its date part."""
    if not isinstance(value, str) or not value.strip():
        raise CalendarError(f"Field {field!r} must be a date in the form YYYY-MM-DD.")
    text = value.strip()[:10]
    try:
        return datetime.strptime(text, DATE_ONLY)
    except ValueError as exc:
        raise CalendarError(f"Invalid date value: {value!r}. Use YYYY-MM-DD.") from exc


def format_time(value: datetime) -> str:
    return value.strftime(MINUTE)


def format_date(value: datetime) -> str:
    return value.strftime(DATE_ONLY)


def clean_text(value: object, field: str, *, required: bool = False) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise CalendarError(f"Field {field!r} must be a string.")
    text = value.strip()
    if required and not text:
        raise CalendarError(f"Field {field!r} is required.")
    return text


def clean_bool(value: object, field: str) -> bool:
    if not isinstance(value, bool):
        raise CalendarError(f"Field {field!r} must be true or false.")
    return value


def clean_repeat(value: object) -> str:
    if value is None:
        return "none"
    if not isinstance(value, str) or value.strip().lower() not in REPEAT_VALUES:
        raise CalendarError("Field 'repeat' must be 'none', 'daily' or 'weekly'.")
    return value.strip().lower()


def event_bounds(event: dict) -> tuple[datetime, datetime]:
    """Return the start and exclusive end of one stored event."""
    if event.get("all_day"):
        start = parse_date(event["start"], "start")
        end_day = parse_date(event.get("end") or event["start"], "end")
        return start, end_day + timedelta(days=1)
    return parse_time(event["start"]), parse_time(event["end"])


def expand_event(event: dict, range_start: datetime, range_end: datetime) -> list[dict]:
    """Expand an event into occurrences that overlap the range."""
    base_start, base_end = event_bounds(event)
    duration = base_end - base_start
    repeat = event.get("repeat") or "none"
    all_day = bool(event.get("all_day"))
    step = {"none": None, "daily": timedelta(days=1), "weekly": timedelta(days=7)}.get(repeat)
    if step is None:
        if base_start < range_end and base_end > range_start:
            return [dict(event)]
        return []
    occurrences: list[dict] = []
    first = 0
    if base_end <= range_start:
        first = max(0, int((range_start - base_start) // step) - 1)
    index = first
    while len(occurrences) < MAX_OCCURRENCES:
        occ_start = base_start + step * index
        if occ_start >= range_end:
            break
        occ_end = occ_start + duration
        if occ_end > range_start:
            copy = dict(event)
            if all_day:
                copy["start"] = format_date(occ_start)
                copy["end"] = format_date(occ_end - timedelta(days=1))
            else:
                copy["start"] = format_time(occ_start)
                copy["end"] = format_time(occ_end)
            occurrences.append(copy)
        index += 1
    return occurrences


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

    @staticmethod
    def _normalize_fields(all_day: bool, start: object, end: object, start_fallback: str | None = None, end_fallback: str | None = None) -> tuple[str, str]:
        """Validate start and end for the all-day or timed form and return stored strings."""
        if all_day:
            start_day = parse_date(start if start else start_fallback, "start")
            raw_end = end if end else (end_fallback if start_fallback is None and end_fallback else None)
            end_day = parse_date(raw_end, "end") if raw_end else start_day
            if end_day < start_day:
                raise CalendarError("The end date must not be before the start date.")
            return format_date(start_day), format_date(end_day)
        start_dt = parse_time(start if start else start_fallback)
        if end:
            end_dt = parse_time(end, is_end=True)
        elif start_fallback is None and end_fallback:
            end_dt = parse_time(end_fallback, is_end=True)
        else:
            end_dt = start_dt + timedelta(hours=1)
        if end_dt <= start_dt:
            raise CalendarError("The end time must be after the start time.")
        return format_time(start_dt), format_time(end_dt)

    def create_event(
        self,
        title: str,
        start: str,
        end: str | None = None,
        notes: str = "",
        all_day: bool = False,
        repeat: str = "none",
    ) -> dict:
        title = clean_text(title, "title", required=True)
        all_day = clean_bool(all_day, "all_day")
        repeat = clean_repeat(repeat)
        start_value, end_value = self._normalize_fields(all_day, start, end)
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
                "start": start_value,
                "end": end_value,
                "all_day": all_day,
                "repeat": repeat,
                "notes": clean_text(notes, "notes"),
                "created_at": now,
                "updated_at": now,
            }
            events.append(event)
            self._save(events)
        return event

    def _expand_range(self, range_start: datetime, range_end: datetime) -> list[dict]:
        with self._lock:
            events = self._load()
        result: list[dict] = []
        for event in events:
            result.extend(expand_event(event, range_start, range_end))
        return self._sorted(result)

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
        return self._expand_range(start_dt, end_dt)

    def upcoming_events(self, from_time: str | None = None, limit: int = 10) -> list[dict]:
        now = parse_time(from_time) if from_time else datetime.now().replace(second=0, microsecond=0)
        try:
            limit = int(limit)
        except (TypeError, ValueError) as exc:
            raise CalendarError("Field 'limit' must be a number.") from exc
        limit = max(1, min(limit, 100))
        events = self._expand_range(now, now + timedelta(days=366))
        result = [event for event in events if event_bounds(event)[1] >= now]
        return result[:limit]

    def search_events(self, query: str) -> list[dict]:
        needle = clean_text(query, "query").lower()
        if not needle:
            return []
        with self._lock:
            events = self._load()
        matches = [
            event for event in events
            if needle in event.get("title", "").lower() or needle in event.get("notes", "").lower()
        ]
        return self._sorted(matches)

    def update_event(self, event_id: str, **changes: object) -> dict:
        if not event_id:
            raise CalendarError("Field 'id' is required.")
        with self._lock:
            events = self._load()
            event = self._find(events, event_id)
            was_all_day = bool(event.get("all_day"))
            all_day = clean_bool(changes["all_day"], "all_day") if changes.get("all_day") is not None else was_all_day
            if "title" in changes and changes["title"] is not None:
                event["title"] = clean_text(changes["title"], "title", required=True)
            if "notes" in changes and changes["notes"] is not None:
                event["notes"] = clean_text(changes["notes"], "notes")
            if "repeat" in changes and changes["repeat"] is not None:
                event["repeat"] = clean_repeat(changes["repeat"])

            start_input = changes.get("start") if changes.get("start") else None
            if "end" in changes:
                end_input = changes.get("end") or None
            else:
                end_input = None
            if all_day:
                start_value, end_value = self._normalize_fields(
                    True,
                    start_input if start_input is not None else event["start"],
                    end_input if end_input is not None else (event["end"] if was_all_day else None),
                )
            else:
                start_value, end_value = self._normalize_fields(
                    False,
                    start_input if start_input is not None else event["start"],
                    end_input if end_input is not None else (event["end"] if not was_all_day else None),
                )
            event["all_day"] = all_day
            event["start"] = start_value
            event["end"] = end_value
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
