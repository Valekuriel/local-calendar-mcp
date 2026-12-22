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
REPEAT_STEPS = {"daily": timedelta(days=1), "weekly": timedelta(days=7)}
WEEKDAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
MAX_OCCURRENCES = 1000
MAX_FREE_SLOTS = 200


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


def clean_byday(value: object) -> list[str]:
    """Validate an optional list of weekday codes for a weekly repeat."""
    if value is None:
        return []
    if isinstance(value, str):
        parts: list[object] = value.replace(",", " ").split()
    elif isinstance(value, list):
        parts = value
    else:
        raise CalendarError("Field 'byday' must be a list of weekday codes like MO, TU, WE, TH, FR, SA, SU.")
    codes: list[str] = []
    for part in parts:
        if not isinstance(part, str) or part.strip().upper() not in WEEKDAYS:
            raise CalendarError("Field 'byday' must contain weekday codes MO, TU, WE, TH, FR, SA or SU.")
        code = part.strip().upper()
        if code not in codes:
            codes.append(code)
    return [code for code in WEEKDAYS if code in codes]


def clean_date_opt(value: object, field: str) -> str:
    """Validate an optional date. An empty value means no date."""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise CalendarError(f"Field {field!r} must be a date in the form YYYY-MM-DD.")
    text = value.strip()
    if not text:
        return ""
    parse_date(text, field)
    return text[:10]


def event_bounds(event: dict) -> tuple[datetime, datetime]:
    """Return the start and exclusive end of one stored event."""
    if event.get("all_day"):
        start = parse_date(event["start"], "start")
        end_day = parse_date(event.get("end") or event["start"], "end")
        return start, end_day + timedelta(days=1)
    return parse_time(event["start"]), parse_time(event["end"])


def event_weekdays(event: dict) -> list[str]:
    """Weekday codes of a weekly series. Old events without byday use the start weekday."""
    byday = [code for code in (event.get("byday") or []) if code in WEEKDAYS]
    if byday:
        return byday
    base_start, _ = event_bounds(event)
    return [WEEKDAYS[base_start.weekday()]]


def occurrence_matches(event: dict, occurrence: str) -> bool:
    """True when the date belongs to the event (as base day or repeat occurrence)."""
    day = parse_date(occurrence, "occurrence")
    base_start, _ = event_bounds(event)
    base_date = base_start.replace(hour=0, minute=0, second=0, microsecond=0)
    repeat = event.get("repeat") or "none"
    if repeat not in REPEAT_STEPS:
        return day == base_date
    until = event.get("repeat_until") or ""
    if until and format_date(day) > until:
        return False
    if repeat == "weekly" and event.get("byday"):
        if day < base_date or WEEKDAYS[day.weekday()] not in event_weekdays(event):
            return False
    else:
        delta = day - base_date
        step = REPEAT_STEPS[repeat].days
        if delta.days < 0 or delta.days % step != 0:
            return False
    return format_date(day) not in (event.get("exdates") or [])


def next_occurrence_date(event: dict, day: datetime) -> datetime | None:
    """Next occurrence day after the given day, or None when no later day exists."""
    repeat = event.get("repeat") or "none"
    if repeat not in REPEAT_STEPS:
        return None
    until = event.get("repeat_until") or ""
    exdates = set(event.get("exdates") or [])
    cursor = day + REPEAT_STEPS[repeat]
    if repeat == "weekly":
        weekdays = set(event_weekdays(event))
        cursor = day + timedelta(days=1)
        found = False
        for _ in range(8):
            if WEEKDAYS[cursor.weekday()] in weekdays and format_date(cursor) not in exdates:
                found = True
                break
            cursor += timedelta(days=1)
        if not found:
            return None
    text = format_date(cursor)
    if until and text > until:
        return None
    return cursor


def expand_event(event: dict, range_start: datetime, range_end: datetime) -> list[dict]:
    """Expand an event into occurrences that overlap the range."""
    base_start, base_end = event_bounds(event)
    duration = base_end - base_start
    repeat = event.get("repeat") or "none"
    all_day = bool(event.get("all_day"))
    step = REPEAT_STEPS.get(repeat)
    if step is None:
        if base_start < range_end and base_end > range_start:
            return [dict(event)]
        return []
    until = event.get("repeat_until") or ""
    exdates = set(event.get("exdates") or [])
    occurrences: list[dict] = []

    def add_occurrence(occ_start: datetime) -> None:
        occ_date = format_date(occ_start)
        occ_end = occ_start + duration
        copy = dict(event)
        if all_day:
            copy["start"] = occ_date
            copy["end"] = format_date(occ_end - timedelta(days=1))
        else:
            copy["start"] = format_time(occ_start)
            copy["end"] = format_time(occ_end)
        copy["occurrence_date"] = occ_date
        copy["series_start"] = event["start"]
        copy["series_end"] = event["end"]
        occurrences.append(copy)

    if repeat == "weekly":
        weekdays = set(event_weekdays(event))
        base_date = base_start.replace(hour=0, minute=0, second=0, microsecond=0)
        clock = base_start - base_date
        day = base_date
        if base_end <= range_start:
            day = max(day, (range_start - duration).replace(hour=0, minute=0, second=0, microsecond=0))
        while len(occurrences) < MAX_OCCURRENCES and day < range_end:
            occ_date = format_date(day)
            if until and occ_date > until:
                break
            if WEEKDAYS[day.weekday()] in weekdays and occ_date not in exdates:
                occ_start = day + clock
                if occ_start + duration > range_start:
                    add_occurrence(occ_start)
            day += timedelta(days=1)
        return occurrences

    first = 0
    if base_end <= range_start:
        first = max(0, int((range_start - base_start) // step) - 1)
    index = first
    while len(occurrences) < MAX_OCCURRENCES:
        occ_start = base_start + step * index
        occ_date = format_date(occ_start)
        if until and occ_date > until:
            break
        if occ_start >= range_end:
            break
        if occ_start + duration > range_start and occ_date not in exdates:
            add_occurrence(occ_start)
        index += 1
    return occurrences


def _parse_clock(value: object, field: str, *, allow_end_of_day: bool = False) -> tuple[int, int]:
    if not isinstance(value, str) or ":" not in value:
        raise CalendarError(f"Field {field!r} must be a time like 08:00.")
    hours_text, minutes_text = value.strip().split(":", 1)
    if not (hours_text.isdigit() and minutes_text.isdigit()):
        raise CalendarError(f"Field {field!r} must be a time like 08:00.")
    hours, minutes = int(hours_text), int(minutes_text)
    if allow_end_of_day and (hours, minutes) == (24, 0):
        return 24, 0
    if not (0 <= hours < 24 and 0 <= minutes < 60):
        raise CalendarError(f"Field {field!r} must be a valid time like 08:00.")
    return hours, minutes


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
    def _new_id(existing: set[str]) -> str:
        event_id = uuid.uuid4().hex[:8]
        while event_id in existing:
            event_id = uuid.uuid4().hex[:8]
        return event_id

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
        repeat_until: str = "",
        byday: object = None,
    ) -> dict:
        title = clean_text(title, "title", required=True)
        all_day = clean_bool(all_day, "all_day")
        repeat = clean_repeat(repeat)
        repeat_until = clean_date_opt(repeat_until, "repeat_until")
        byday = clean_byday(byday) if repeat == "weekly" else []
        start_value, end_value = self._normalize_fields(all_day, start, end)
        if repeat_until:
            if start_value[:10] > repeat_until:
                raise CalendarError("The series end must not be before the first occurrence.")
            if repeat == "none":
                repeat_until = ""
        with self._lock:
            events = self._load()
            now = format_time(datetime.now())
            event = {
                "id": self._new_id({item["id"] for item in events}),
                "title": title,
                "start": start_value,
                "end": end_value,
                "all_day": all_day,
                "repeat": repeat,
                "repeat_until": repeat_until,
                "byday": byday,
                "exdates": [],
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

    def _apply_changes(self, event: dict, changes: dict) -> None:
        """Validate and apply field changes to one event dict in place."""
        was_all_day = bool(event.get("all_day"))
        all_day = clean_bool(changes["all_day"], "all_day") if changes.get("all_day") is not None else was_all_day
        if "title" in changes and changes["title"] is not None:
            event["title"] = clean_text(changes["title"], "title", required=True)
        if "notes" in changes and changes["notes"] is not None:
            event["notes"] = clean_text(changes["notes"], "notes")
        if "repeat" in changes and changes["repeat"] is not None:
            event["repeat"] = clean_repeat(changes["repeat"])
        start_input = changes.get("start") if changes.get("start") else None
        end_input = (changes.get("end") or None) if "end" in changes else None
        start_source = start_input if start_input is not None else event["start"]
        end_source = end_input if end_input is not None else (event["end"] if was_all_day == all_day else None)
        start_value, end_value = self._normalize_fields(all_day, start_source, end_source)
        event["all_day"] = all_day
        event["start"] = start_value
        event["end"] = end_value
        if "repeat_until" in changes and changes["repeat_until"] is not None:
            until = clean_date_opt(changes["repeat_until"], "repeat_until")
            if until and start_value[:10] > until:
                raise CalendarError("The series end must not be before the first occurrence.")
            event["repeat_until"] = until if event["repeat"] != "none" else ""
        if "byday" in changes and changes["byday"] is not None:
            event["byday"] = clean_byday(changes["byday"])
        event.setdefault("repeat_until", "")
        event.setdefault("byday", [])
        event.setdefault("exdates", [])
        if event["repeat"] != "weekly":
            event["byday"] = []
        if event["repeat"] == "none":
            event["repeat_until"] = ""
            event["exdates"] = []
        event["updated_at"] = format_time(datetime.now())

    def update_event(self, event_id: str, *, occurrence: str | None = None, **changes: object) -> dict:
        if not event_id:
            raise CalendarError("Field 'id' is required.")
        with self._lock:
            events = self._load()
            event = self._find(events, event_id)
            recurring = (event.get("repeat") or "none") != "none"
            if occurrence and recurring:
                if not occurrence_matches(event, occurrence):
                    raise CalendarError(f"Date {occurrence} is not part of this series.")
                day = parse_date(occurrence, "occurrence")
                found = expand_event(event, day, day + timedelta(days=1))
                if not found:
                    raise CalendarError(f"Date {occurrence} is not part of this series.")
                single = {"id": self._new_id({item["id"] for item in events})}
                for key in ("title", "start", "end", "all_day", "repeat", "notes"):
                    single[key] = found[0][key]
                single["repeat"] = clean_repeat(changes.get("repeat")) if changes.get("repeat") is not None else "none"
                single["repeat_until"] = ""
                single["byday"] = []
                single["exdates"] = []
                now = format_time(datetime.now())
                single["created_at"] = now
                single["updated_at"] = now
                occurrence_day = format_date(day)
                event.setdefault("exdates", [])
                if occurrence_day not in event["exdates"]:
                    event["exdates"].append(occurrence_day)
                event["updated_at"] = now
                # Apply only fields that make sense for the single copy.
                single_changes = {key: value for key, value in changes.items() if key != "repeat"}
                self._apply_changes(single, single_changes)
                events.append(single)
                self._save(events)
                return single
            self._apply_changes(event, changes)
            self._save(events)
        return event

    def delete_event(self, event_id: str, occurrence: str | None = None) -> dict:
        if not event_id:
            raise CalendarError("Field 'id' is required.")
        with self._lock:
            events = self._load()
            event = self._find(events, event_id)
            recurring = (event.get("repeat") or "none") != "none"
            if occurrence and recurring:
                if not occurrence_matches(event, occurrence):
                    raise CalendarError(f"Date {occurrence} is not part of this series.")
                base_start, base_end = event_bounds(event)
                occurrence_day = parse_date(occurrence, "occurrence")
                base_date = base_start.replace(hour=0, minute=0, second=0, microsecond=0)
                if occurrence_day == base_date:
                    next_day = next_occurrence_date(event, base_date)
                    if next_day is None:
                        events.remove(event)
                    else:
                        duration = base_end - base_start
                        next_start = next_day + (base_start - base_date)
                        if event.get("all_day"):
                            event["start"] = format_date(next_start)
                            event["end"] = format_date(next_start + duration - timedelta(days=1))
                        else:
                            event["start"] = format_time(next_start)
                            event["end"] = format_time(next_start + duration)
                        event["updated_at"] = format_time(datetime.now())
                else:
                    event.setdefault("exdates", [])
                    if format_date(occurrence_day) not in event["exdates"]:
                        event["exdates"].append(format_date(occurrence_day))
                    event["updated_at"] = format_time(datetime.now())
                self._save(events)
                return event
            events.remove(event)
            self._save(events)
        return event

    def move_event(self, event_id: str, start: str, occurrence: str | None = None) -> dict:
        """Move an event to a new start and keep its duration."""
        if not event_id:
            raise CalendarError("Field 'id' is required.")
        with self._lock:
            events = self._load()
            event = self._find(events, event_id)
        target = event
        recurring = (event.get("repeat") or "none") != "none"
        if occurrence and recurring:
            if not occurrence_matches(event, occurrence):
                raise CalendarError(f"Date {occurrence} is not part of this series.")
            day = parse_date(occurrence, "occurrence")
            found = expand_event(event, day, day + timedelta(days=1))
            if not found:
                raise CalendarError(f"Date {occurrence} is not part of this series.")
            target = found[0]
        old_start, old_end = event_bounds(target)
        duration = old_end - old_start
        if target.get("all_day"):
            new_start = parse_date(start, "start")
            if recurring and not occurrence:
                # Series start dates move as whole days.
                new_end = new_start + duration - timedelta(days=1)
                return self.update_event(event_id, start=format_date(new_start), end=format_date(new_end))
            new_end = new_start + duration - timedelta(days=1)
            new_start_text, new_end_text = format_date(new_start), format_date(new_end)
        else:
            new_start = parse_time(start)
            new_start_text, new_end_text = format_time(new_start), format_time(new_start + duration)
        if recurring and occurrence:
            return self.update_event(event_id, occurrence=occurrence, start=new_start_text, end=new_end_text)
        return self.update_event(event_id, start=new_start_text, end=new_end_text)

    def end_series(self, event_id: str, last_date: str = "") -> dict:
        """Stop a repeating event. With last_date the series ends on that day; without it the repeat stops and the first event stays."""
        if not event_id:
            raise CalendarError("Field 'id' is required.")
        with self._lock:
            events = self._load()
            event = self._find(events, event_id)
        if (event.get("repeat") or "none") == "none":
            raise CalendarError("This event does not repeat.")
        if last_date:
            until = clean_date_opt(last_date, "last_date")
            if not until:
                raise CalendarError("Field 'last_date' must be a date in the form YYYY-MM-DD.")
            return self.update_event(event_id, repeat_until=until)
        return self.update_event(event_id, repeat="none")

    def all_events(self) -> list[dict]:
        with self._lock:
            return self._load()

    def import_events(self, items: object, replace: bool = False) -> dict:
        """Import stored event objects. In merge mode only events with new ids are added."""
        if not isinstance(items, list):
            raise CalendarError("Field 'events' must be a list.")
        cleaned: list[dict] = []
        for index, item in enumerate(items):
            if not isinstance(item, dict):
                raise CalendarError(f"Event {index} must be an object.")
            event_id = clean_text(item.get("id"), "id", required=True)
            title = clean_text(item.get("title"), "title", required=True)
            all_day = bool(item.get("all_day", False))
            start, end = self._normalize_fields(all_day, item.get("start"), item.get("end"))
            repeat = clean_repeat(item.get("repeat"))
            repeat_until = clean_date_opt(item.get("repeat_until"), "repeat_until")
            byday = clean_byday(item.get("byday")) if repeat == "weekly" else []
            exdates = item.get("exdates") or []
            if not isinstance(exdates, list) or any(not isinstance(day, str) for day in exdates):
                raise CalendarError(f"Event {index} has an invalid 'exdates' list.")
            cleaned.append({
                "id": event_id,
                "title": title,
                "start": start,
                "end": end,
                "all_day": all_day,
                "repeat": repeat,
                "repeat_until": repeat_until if repeat != "none" else "",
                "byday": byday,
                "exdates": [day for day in exdates if day] if repeat != "none" else [],
                "notes": clean_text(item.get("notes"), "notes"),
                "created_at": clean_text(item.get("created_at"), "created_at"),
                "updated_at": format_time(datetime.now()),
            })
        with self._lock:
            events = [] if replace else self._load()
            existing = {event["id"] for event in events}
            added = 0
            for event in cleaned:
                if event["id"] in existing:
                    continue
                events.append(event)
                existing.add(event["id"])
                added += 1
            self._save(events)
        return {"added": added, "total": len(events), "replaced": replace}

    def free_slots(
        self,
        start: str,
        end: str,
        min_minutes: int = 30,
        day_start: str = "08:00",
        day_end: str = "22:00",
    ) -> list[dict]:
        """Find free gaps between timed events inside the day window of each day in the range."""
        range_start = parse_time(start)
        range_end = parse_time(end, is_end=True)
        if range_end <= range_start:
            raise CalendarError("The end of the range must be after its start.")
        try:
            min_minutes = int(min_minutes)
        except (TypeError, ValueError) as exc:
            raise CalendarError("Field 'min_minutes' must be a number.") from exc
        if not 1 <= min_minutes <= 1440:
            raise CalendarError("Field 'min_minutes' must be between 1 and 1440.")
        start_h, start_m = _parse_clock(day_start, "day_start")
        end_h, end_m = _parse_clock(day_end, "day_end", allow_end_of_day=True)
        if (end_h * 60 + end_m) <= (start_h * 60 + start_m):
            raise CalendarError("Field 'day_end' must be after 'day_start'.")
        busy: list[tuple[datetime, datetime]] = []
        for event in self._expand_range(range_start, range_end):
            if event.get("all_day"):
                continue
            ev_start, ev_end = event_bounds(event)
            ev_start, ev_end = max(ev_start, range_start), min(ev_end, range_end)
            if ev_start < ev_end:
                busy.append((ev_start, ev_end))
        busy.sort()
        merged: list[tuple[datetime, datetime]] = []
        for item_start, item_end in busy:
            if merged and item_start <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], item_end))
            else:
                merged.append((item_start, item_end))
        slots: list[dict] = []
        day = range_start.replace(hour=0, minute=0, second=0, microsecond=0)
        while day < range_end and len(slots) < MAX_FREE_SLOTS:
            window_start = max(day + timedelta(hours=start_h, minutes=start_m), range_start)
            window_end = min(day + timedelta(hours=end_h, minutes=end_m), range_end)
            cursor = window_start
            if window_end > window_start:
                for busy_start, busy_end in merged:
                    if busy_end <= cursor:
                        continue
                    if busy_start >= window_end:
                        break
                    if busy_start > cursor:
                        self._add_slot(slots, cursor, min(busy_start, window_end), min_minutes)
                    cursor = max(cursor, busy_end)
                    if cursor >= window_end:
                        break
                if cursor < window_end:
                    self._add_slot(slots, cursor, window_end, min_minutes)
            day += timedelta(days=1)
        return slots

    @staticmethod
    def _add_slot(slots: list[dict], gap_start: datetime, gap_end: datetime, min_minutes: int) -> None:
        minutes = int((gap_end - gap_start).total_seconds() // 60)
        if minutes >= min_minutes and len(slots) < MAX_FREE_SLOTS:
            slots.append({"start": format_time(gap_start), "end": format_time(gap_end), "minutes": minutes})
