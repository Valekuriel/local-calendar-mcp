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
        self.assertFalse(event["all_day"])
        self.assertEqual(event["repeat"], "none")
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
            self.store.create_event("Bad repeat", "2026-12-21T10:00", repeat="monthly")
        with self.assertRaises(CalendarError):
            self.store.create_event("Bad day", "2026-12-21", all_day=True, end="2026-12-20")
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

    def test_all_day_event(self) -> None:
        event = self.store.create_event("Holiday", "2026-12-21", all_day=True)
        self.assertTrue(event["all_day"])
        self.assertEqual((event["start"], event["end"]), ("2026-12-21", "2026-12-21"))
        self.assertEqual(len(self.store.list_events(date="2026-12-21")), 1)
        self.assertEqual(self.store.list_events(date="2026-12-22"), [])

        multi = self.store.create_event("Trip", "2026-12-24", "2026-12-26", all_day=True)
        self.assertEqual(len(self.store.list_events(date="2026-12-25")), 1)
        self.assertEqual(len(self.store.list_events(date="2026-12-27")), 0)

        timed = self.store.update_event(event["id"], all_day=False, start="2026-12-21T18:00", end="2026-12-21T20:00")
        self.assertFalse(timed["all_day"])
        self.assertEqual(timed["start"], "2026-12-21T18:00")
        # Switching back without an end uses the start day.
        day_again = self.store.update_event(event["id"], all_day=True)
        self.assertEqual((day_again["start"], day_again["end"]), ("2026-12-21", "2026-12-21"))
        self.assertEqual(multi["id"], multi["id"])

    def test_daily_and_weekly_repeat(self) -> None:
        daily = self.store.create_event("Standup", "2026-12-21T09:00", repeat="daily")
        self.assertEqual(len(self.store.list_events(date="2026-12-21")), 1)
        self.assertEqual(len(self.store.list_events(date="2026-12-25")), 1)
        self.assertEqual(self.store.list_events(date="2026-12-25")[0]["id"], daily["id"])
        self.assertEqual(len(self.store.list_events(start="2026-12-21", end="2026-12-27")), 7)
        self.assertEqual(len(self.store.list_events(date="2026-12-20")), 0)

        weekly = self.store.create_event("Gym", "2026-12-21T18:00", "2026-12-21T19:00", repeat="weekly")
        week_ids = [event["id"] for event in self.store.list_events(date="2026-12-28")]
        self.assertIn(weekly["id"], week_ids)
        self.assertEqual(len(week_ids), 2)
        self.assertEqual([event["id"] for event in self.store.list_events(date="2026-12-22")], [daily["id"]])
        upcoming = self.store.upcoming_events("2026-12-21T08:00", limit=4)
        self.assertEqual([event["start"] for event in upcoming[:3]], ["2026-12-21T09:00", "2026-12-21T18:00", "2026-12-22T09:00"])

        all_day_daily = self.store.create_event("Streak", "2026-12-21", all_day=True, repeat="daily")
        day_ids = [event["id"] for event in self.store.list_events(date="2026-12-23")]
        self.assertIn(all_day_daily["id"], day_ids)
        self.assertEqual(len(day_ids), 2)

        stopped = self.store.update_event(daily["id"], repeat="none")
        self.assertEqual(stopped["repeat"], "none")
        self.assertEqual([event["id"] for event in self.store.list_events(date="2026-12-25")], [all_day_daily["id"]])

    def test_search_events(self) -> None:
        self.store.create_event("Dentist", "2026-12-21T10:00", notes="Bring insurance card")
        self.store.create_event("Lunch", "2026-12-22T12:00")
        self.assertEqual(len(self.store.search_events("dent")), 1)
        self.assertEqual(self.store.search_events("insurance")[0]["title"], "Dentist")
        self.assertEqual(self.store.search_events("nothing"), [])

    def test_repeat_until(self) -> None:
        daily = self.store.create_event("Standup", "2026-12-21T09:00", repeat="daily", repeat_until="2026-12-23")
        self.assertEqual(daily["repeat_until"], "2026-12-23")
        self.assertEqual(len(self.store.list_events(start="2026-12-21", end="2026-12-27")), 3)
        self.assertEqual(self.store.list_events(date="2026-12-24"), [])
        with self.assertRaises(CalendarError):
            self.store.create_event("Bad", "2026-12-24T09:00", repeat="daily", repeat_until="2026-12-23")
        until = self.store.update_event(daily["id"], repeat_until="2026-12-25")
        self.assertEqual(len(self.store.list_events(date="2026-12-25")), 1)
        cleared = self.store.update_event(daily["id"], repeat_until="")
        self.assertEqual(cleared["repeat_until"], "")
        self.assertEqual(len(self.store.list_events(date="2026-12-31")), 1)

    def test_weekly_byday_series(self) -> None:
        series = self.store.create_event(
            "Crafthost", "2026-12-21T14:45", "2026-12-21T23:59",
            repeat="weekly", repeat_until="2027-07-31", byday=["FR", "MO", "TU", "WE", "TH", "MO"],
        )
        self.assertEqual(series["byday"], ["MO", "TU", "WE", "TH", "FR"])
        self.assertEqual(series["repeat_until"], "2027-07-31")
        week = self.store.list_events(start="2026-12-21", end="2026-12-27")
        self.assertEqual([item["occurrence_date"] for item in week], ["2026-12-21", "2026-12-22", "2026-12-23", "2026-12-24", "2026-12-25"])
        self.assertEqual(week[0]["start"], "2026-12-21T14:45")
        self.assertEqual(week[0]["end"], "2026-12-21T23:59")
        self.assertEqual(self.store.list_events(date="2026-12-26"), [])
        self.assertEqual(len(self.store.list_events(start="2027-07-26", end="2027-08-01")), 5)
        self.assertEqual(self.store.list_events(date="2027-08-01"), [])
        self.assertEqual(self.store.list_events(date="2027-07-31"), [])
        self.assertEqual(len(self.store.search_events("craft")), 1)

        # Changing the weekdays updates the whole series.
        changed = self.store.update_event(series["id"], byday=["SA", "SU"], start="2026-12-26T10:00", end="2026-12-26T12:00")
        self.assertEqual(changed["byday"], ["SA", "SU"])
        self.assertEqual([item["occurrence_date"] for item in self.store.list_events(start="2026-12-21", end="2026-12-27")], ["2026-12-26", "2026-12-27"])

        # One occurrence split off keeps the series and skips that day.
        single = self.store.update_event(series["id"], occurrence="2026-12-27", title="Crafthost extra")
        self.assertEqual((single["title"], single["repeat"], single["byday"]), ("Crafthost extra", "none", []))
        day = self.store.list_events(date="2026-12-27")
        self.assertEqual([(item["title"], item["start"]) for item in day], [("Crafthost extra", "2026-12-27T10:00")])

        # Removing the first occurrence moves the start to the next weekday of the series.
        self.store.delete_event(series["id"], occurrence="2026-12-26")
        moved = [item for item in self.store.all_events() if item["id"] == series["id"]][0]
        self.assertEqual(moved["start"], "2027-01-02T10:00")
        self.assertEqual(len(self.store.list_events(date="2026-12-26")), 0)

        with self.assertRaises(CalendarError):
            self.store.create_event("Bad", "2026-12-21T10:00", repeat="weekly", byday=["XX"])
        daily = self.store.create_event("Daily", "2026-12-21T09:00", repeat="daily", byday=["MO"])
        self.assertEqual(daily["byday"], [])
        plain = self.store.create_event("Plain weekly", "2026-12-21T18:00", repeat="weekly")
        self.assertEqual(plain["byday"], [])
        self.assertEqual(len(self.store.list_events(date="2026-12-28")), 2)

        exported = [item for item in self.store.all_events() if item["id"] == series["id"]]
        other = CalendarStore(Path(self.tmp.name) / "other.json")
        other.import_events(exported)
        imported = other.all_events()[0]
        self.assertEqual(imported["byday"], ["SA", "SU"])
        self.assertEqual([item["occurrence_date"] for item in other.list_events(date="2027-01-03")], ["2027-01-03"])

    def test_single_occurrence_edit_and_delete(self) -> None:
        daily = self.store.create_event("Standup", "2026-12-21T09:00", repeat="daily")
        single = self.store.update_event(daily["id"], occurrence="2026-12-23", title="Standup long", start="2026-12-23T10:00", end="2026-12-23T11:00")
        self.assertNotEqual(single["id"], daily["id"])
        self.assertEqual((single["title"], single["repeat"], single["start"]), ("Standup long", "none", "2026-12-23T10:00"))
        day23 = self.store.list_events(date="2026-12-23")
        self.assertEqual([(item["title"], item["start"]) for item in day23], [("Standup long", "2026-12-23T10:00")])
        self.assertEqual(self.store.list_events(date="2026-12-22")[0]["title"], "Standup")
        self.assertEqual(self.store.list_events(date="2026-12-24")[0]["title"], "Standup")

        self.store.delete_event(daily["id"], occurrence="2026-12-25")
        self.assertEqual(self.store.list_events(date="2026-12-25"), [])
        self.assertEqual(len(self.store.list_events(date="2026-12-26")), 1)
        with self.assertRaises(CalendarError):
            self.store.delete_event(daily["id"], occurrence="2026-12-25")
        with self.assertRaises(CalendarError):
            self.store.update_event(daily["id"], occurrence="2026-12-23", title="x")

        # Removing the first occurrence moves the series start by one step.
        second = self.store.create_event("Weekly", "2026-12-21T18:00", "2026-12-21T19:00", repeat="weekly", repeat_until="2027-01-11")
        self.store.delete_event(second["id"], occurrence="2026-12-21")
        self.assertNotIn(second["id"], [item["id"] for item in self.store.list_events(date="2026-12-21")])
        self.assertIn(second["id"], [item["id"] for item in self.store.list_events(date="2026-12-28")])
        moved = [item for item in self.store.all_events() if item["id"] == second["id"]][0]
        self.assertEqual(moved["start"], "2026-12-28T18:00")

    def test_move_event(self) -> None:
        event = self.store.create_event("Dentist", "2026-12-21T10:00", "2026-12-21T11:30")
        moved = self.store.move_event(event["id"], "2026-12-22T14:00")
        self.assertEqual((moved["start"], moved["end"]), ("2026-12-22T14:00", "2026-12-22T15:30"))
        day = self.store.create_event("Holiday", "2026-12-24", "2026-12-26", all_day=True)
        moved_day = self.store.move_event(day["id"], "2026-12-25")
        self.assertEqual((moved_day["start"], moved_day["end"]), ("2026-12-25", "2026-12-27"))
        daily = self.store.create_event("Standup", "2026-12-21T09:00", repeat="daily")
        single = self.store.move_event(daily["id"], "2026-12-23T11:00", occurrence="2026-12-23")
        self.assertEqual((single["start"], single["end"], single["repeat"]), ("2026-12-23T11:00", "2026-12-23T12:00", "none"))
        self.assertEqual(self.store.list_events(date="2026-12-24")[0]["start"], "2026-12-24T09:00")
        self.assertEqual(self.store.list_events(date="2026-12-23")[0]["start"], "2026-12-23T11:00")

    def test_end_series(self) -> None:
        daily = self.store.create_event("Standup", "2026-12-21T09:00", repeat="daily")
        ended = self.store.end_series(daily["id"], last_date="2026-12-23")
        self.assertEqual((ended["repeat"], ended["repeat_until"]), ("daily", "2026-12-23"))
        self.assertEqual(len(self.store.list_events(start="2026-12-21", end="2026-12-27")), 3)
        stopped = self.store.end_series(daily["id"])
        self.assertEqual((stopped["repeat"], stopped["repeat_until"]), ("none", ""))
        self.assertEqual(len(self.store.list_events(start="2026-12-21", end="2026-12-27")), 1)
        with self.assertRaises(CalendarError):
            self.store.end_series(daily["id"])
        with self.assertRaises(CalendarError):
            self.store.end_series(self.store.create_event("Once", "2026-12-21T09:00")["id"])

    def test_free_slots(self) -> None:
        self.store.create_event("Standup", "2026-12-21T09:00", "2026-12-21T10:00")
        self.store.create_event("Lunch", "2026-12-21T12:00", "2026-12-21T13:00", repeat="daily")
        self.store.create_event("Holiday", "2026-12-22", all_day=True)
        slots = self.store.free_slots("2026-12-21", "2026-12-21", 30, "08:00", "17:00")
        self.assertEqual(
            [(slot["start"][11:], slot["end"][11:], slot["minutes"]) for slot in slots],
            [("08:00", "09:00", 60), ("10:00", "12:00", 120), ("13:00", "17:00", 240)],
        )
        short = self.store.free_slots("2026-12-21", "2026-12-21", 90, "08:00", "17:00")
        self.assertEqual([slot["minutes"] for slot in short], [120, 240])
        next_day = self.store.free_slots("2026-12-22", "2026-12-22", 120, "09:00", "17:00")
        self.assertEqual([(slot["start"][11:], slot["end"][11:]) for slot in next_day], [("09:00", "12:00"), ("13:00", "17:00")])
        with self.assertRaises(CalendarError):
            self.store.free_slots("2026-12-21", "2026-12-21", 30, "17:00", "08:00")

    def test_export_import(self) -> None:
        first = self.store.create_event("Dentist", "2026-12-21T10:00", repeat="weekly", repeat_until="2026-12-31")
        exported = self.store.all_events()
        self.assertEqual(len(exported), 1)
        other = CalendarStore(Path(self.tmp.name) / "other.json")
        merged = other.import_events(exported)
        self.assertEqual(merged, {"added": 1, "total": 1, "replaced": False})
        self.assertEqual(other.import_events(exported)["added"], 0)
        self.assertEqual(other.list_events(date="2026-12-28")[0]["id"], first["id"])
        with self.assertRaises(CalendarError):
            other.import_events([{"id": "x", "title": ""}])
        with self.assertRaises(CalendarError):
            other.import_events([{"id": "x", "title": "Bad start", "start": "nope"}])
        with self.assertRaises(CalendarError):
            other.import_events("not a list")
        new = other.import_events([{"id": "new1", "title": "Only", "start": "2026-12-24T08:00"}], replace=True)
        self.assertEqual(new, {"added": 1, "total": 1, "replaced": True})
        self.assertEqual([item["id"] for item in other.all_events()], ["new1"])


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

    def test_search_todos(self) -> None:
        self.store.create_todo("Fix login bug", notes="Check token refresh")
        self.store.create_todo("Write docs")
        self.assertEqual([todo["title"] for todo in self.store.search_todos("login")], ["Fix login bug"])
        self.assertEqual([todo["title"] for todo in self.store.search_todos("TOKEN")], ["Fix login bug"])
        self.assertEqual(self.store.search_todos("zzz"), [])

    def test_export_import_todos(self) -> None:
        created = self.store.create_todo("Ship it", notes="Friday", due="2026-12-26")
        self.store.complete_todo(created["id"])
        exported = self.store.all_todos()
        other = TodoStore(Path(self.tmp.name) / "other-todos.json")
        self.assertEqual(other.import_todos(exported), {"added": 1, "total": 1, "replaced": False})
        self.assertEqual(other.import_todos(exported)["added"], 0)
        imported = other.list_todos()[0]
        self.assertEqual((imported["title"], imported["done"], imported["due"]), ("Ship it", True, "2026-12-26"))
        with self.assertRaises(CalendarError):
            other.import_todos([{"id": "x"}])
        with self.assertRaises(CalendarError):
            other.import_todos([{"id": "x", "title": "Bad", "due": "tomorrow"}])
        replaced = other.import_todos([{"id": "y", "title": "Fresh"}], replace=True)
        self.assertEqual(replaced, {"added": 1, "total": 1, "replaced": True})

    def test_data_persists_in_file(self) -> None:
        created = self.store.create_todo("Persisted")
        second = TodoStore(self.store.path)
        self.assertEqual(second.list_todos()[0]["id"], created["id"])


class StdioTests(unittest.TestCase):
    def run_stdio(self, messages: list[dict], data_path: Path, todos_path: Path) -> dict:
        stdin = "".join(json.dumps(message) + "\n" for message in messages)
        result = subprocess.run(
            [sys.executable, str(ROOT / "server.py"), "--data", str(data_path), "--todos", str(todos_path)],
            input=stdin, capture_output=True, text=True, timeout=20, check=True,
        )
        return {item["id"]: item for item in (json.loads(line) for line in result.stdout.splitlines())}

    def test_stdio_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_path = Path(tmp) / "events.json"
            todos_path = Path(tmp) / "todos.json"
            raw = self.run_stdio([
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "create_event", "arguments": {"title": "Call", "start": "2026-12-21T15:00"}}},
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "list_events", "arguments": {"date": "2026-12-21"}}},
                {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "create_todo", "arguments": {"title": "Ship it", "due": "2026-12-31"}}},
                {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "search", "arguments": {"query": "ship"}}},
            ], data_path, todos_path)
            self.assertEqual(raw[1]["result"]["serverInfo"]["name"], "local-calendar")
            names = {tool["name"] for tool in raw[2]["result"]["tools"]}
            self.assertEqual(names, {
                "create_event", "list_events", "update_event", "delete_event", "upcoming_events", "search",
                "find_free_slots", "move_event", "end_series", "export_data", "import_data",
                "create_todo", "list_todos", "complete_todo", "update_todo", "delete_todo",
            })
            created_event = json.loads(raw[3]["result"]["content"][0]["text"])
            listed = json.loads(raw[4]["result"]["content"][0]["text"])
            self.assertEqual(created_event["id"], listed[0]["id"])
            todo = json.loads(raw[5]["result"]["content"][0]["text"])
            found = json.loads(raw[6]["result"]["content"][0]["text"])
            self.assertEqual([item["id"] for item in found["todos"]], [todo["id"]])
            self.assertEqual(found["events"], [])

            todo_id = todo["id"]
            raw = self.run_stdio([
                {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "update_todo", "arguments": {"id": todo_id, "title": "Ship it now"}}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "complete_todo", "arguments": {"id": todo_id}}},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "list_todos", "arguments": {"status": "done"}}},
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "delete_todo", "arguments": {"id": todo_id}}},
                {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "create_event", "arguments": {"title": "Standup", "start": "2026-12-21T09:00", "all_day": False, "repeat": "daily"}}},
                {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "list_events", "arguments": {"date": "2026-12-23"}}},
            ], data_path, todos_path)
            updated = json.loads(raw[1]["result"]["content"][0]["text"])
            self.assertEqual((updated["title"], updated["due"]), ("Ship it now", "2026-12-31"))
            self.assertTrue(json.loads(raw[2]["result"]["content"][0]["text"])["done"])
            done_list = json.loads(raw[3]["result"]["content"][0]["text"])
            self.assertEqual([item["id"] for item in done_list], [todo_id])
            self.assertEqual(json.loads(raw[4]["result"]["content"][0]["text"])["id"], todo_id)
            daily = json.loads(raw[5]["result"]["content"][0]["text"])
            self.assertEqual(daily["repeat"], "daily")
            repeated = json.loads(raw[6]["result"]["content"][0]["text"])
            self.assertEqual([item["id"] for item in repeated], [daily["id"]])

            raw = self.run_stdio([
                {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "find_free_slots", "arguments": {"start": "2026-12-21", "end": "2026-12-21", "min_minutes": 60}}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "move_event", "arguments": {"id": daily["id"], "start": "2026-12-23T11:00", "occurrence": "2026-12-23"}}},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "end_series", "arguments": {"id": daily["id"], "last_date": "2026-12-25"}}},
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "export_data", "arguments": {}}},
                {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "update_event", "arguments": {"id": daily["id"], "occurrence": "2026-12-22", "title": "Standup extra"}}},
                {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "delete_event", "arguments": {"id": daily["id"], "occurrence": "2026-12-24"}}},
            ], data_path, todos_path)
            slots = json.loads(raw[1]["result"]["content"][0]["text"])
            self.assertEqual(slots[0]["start"], "2026-12-21T08:00")
            self.assertEqual(slots[0]["minutes"], 60)
            self.assertEqual(json.loads(raw[2]["result"]["content"][0]["text"])["start"], "2026-12-23T11:00")
            self.assertEqual(json.loads(raw[3]["result"]["content"][0]["text"])["repeat_until"], "2026-12-25")
            export = json.loads(raw[4]["result"]["content"][0]["text"])
            self.assertEqual(export["counts"]["events"], 3)
            self.assertEqual(json.loads(raw[5]["result"]["content"][0]["text"])["title"], "Standup extra")
            self.assertNotIn("isError", raw[6]["result"])
            final = self.run_stdio([
                {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "list_events", "arguments": {"start": "2026-12-21", "end": "2026-12-28"}}},
            ], data_path, todos_path)
            titles = [item["title"] for item in json.loads(final[1]["result"]["content"][0]["text"])]
            self.assertEqual(titles.count("Standup"), 3)
            self.assertEqual(titles.count("Standup extra"), 1)
            self.assertEqual(sum(1 for title in titles if title.startswith("Standup")), 4)


    def test_stdio_weekly_byday(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            raw = self.run_stdio([
                {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "create_event", "arguments": {
                    "title": "Shifts", "start": "2026-12-21T14:45", "end": "2026-12-21T23:59",
                    "repeat": "weekly", "byday": ["MO", "FR"], "repeat_until": "2027-07-31",
                }}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "list_events", "arguments": {"date": "2026-12-25"}}},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "list_events", "arguments": {"date": "2026-12-26"}}},
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "update_event", "arguments": {"id": "id", "byday": ["SA"]}}},
            ], Path(tmp) / "events.json", Path(tmp) / "todos.json")
            created = json.loads(raw[1]["result"]["content"][0]["text"])
            self.assertEqual(created["byday"], ["MO", "FR"])
            friday = json.loads(raw[2]["result"]["content"][0]["text"])
            self.assertEqual([item["id"] for item in friday], [created["id"]])
            self.assertEqual(json.loads(raw[3]["result"]["content"][0]["text"]), [])
            self.assertIn("isError", raw[4]["result"])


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
        for text in ("Local Calendar", "To-dos", "Month", "Week", "All day", "Overdue", "Repeat until", "Repeat on", "This occurrence only", "End date (inclusive)"):
            self.assertIn(text, page)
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

    def test_rest_all_day_and_repeat(self) -> None:
        status, all_day = self.request("POST", "/api/events", {"title": "Holiday", "start": "2026-12-21", "all_day": True})
        self.assertEqual(status, 201)
        self.assertTrue(all_day["all_day"])
        status, weekly = self.request("POST", "/api/events", {"title": "Gym", "start": "2026-12-21T18:00", "end": "2026-12-21T19:00", "repeat": "weekly"})
        self.assertEqual(status, 201)
        self.assertEqual(weekly["repeat"], "weekly")
        status, events = self.request("GET", "/api/events?date=2026-12-28")
        self.assertEqual((status, [item["id"] for item in events]), (200, [weekly["id"]]))
        status, changed = self.request("PATCH", f"/api/events/{weekly['id']}", {"repeat": "none", "all_day": True, "start": "2026-12-28", "end": "2026-12-28"})
        self.assertEqual((status, changed["repeat"], changed["all_day"]), (200, "none", True))
        status, bad = self.request("POST", "/api/events", {"title": "Bad", "start": "2026-12-21T10:00", "repeat": "yearly"})
        self.assertEqual(status, 400)
        status, shifts = self.request("POST", "/api/events", {
            "title": "Shifts", "start": "2026-12-21T14:45", "end": "2026-12-21T23:59",
            "repeat": "weekly", "byday": ["MO", "FR"], "repeat_until": "2027-07-31",
        })
        self.assertEqual((status, shifts["byday"], shifts["repeat_until"]), (201, ["MO", "FR"], "2027-07-31"))
        status, tuesday = self.request("GET", "/api/events?date=2026-12-22")
        self.assertEqual((status, tuesday), (200, []))
        status, monday = self.request("GET", "/api/events?date=2026-12-28")
        self.assertEqual(status, 200)
        self.assertIn(shifts["id"], [item["id"] for item in monday])
        status, after = self.request("GET", "/api/events?date=2027-08-01")
        self.assertEqual((status, after), (200, []))

    def test_rest_multi_day_and_occurrence(self) -> None:
        status, trip = self.request("POST", "/api/events", {"title": "Trip", "start": "2026-12-24", "end": "2026-12-26", "all_day": True})
        self.assertEqual(status, 201)
        self.assertEqual(len(self.request("GET", "/api/events?date=2026-12-25")[1]), 1)
        status, changed = self.request("PATCH", f"/api/events/{trip['id']}", {"end": "2026-12-27"})
        self.assertEqual((status, changed["end"]), (200, "2026-12-27"))

        status, daily = self.request("POST", "/api/events", {"title": "Standup", "start": "2026-12-21T09:00", "repeat": "daily", "repeat_until": "2026-12-23"})
        self.assertEqual((status, daily["repeat_until"]), (201, "2026-12-23"))
        status, single = self.request("PATCH", f"/api/events/{daily['id']}?occurrence=2026-12-22", {"title": "Standup special"})
        self.assertEqual((status, single["title"], single["repeat"]), (200, "Standup special", "none"))
        status, day = self.request("GET", "/api/events?date=2026-12-22")
        self.assertEqual([item["title"] for item in day], ["Standup special"])
        status, _ = self.request("DELETE", f"/api/events/{daily['id']}?occurrence=2026-12-23")
        self.assertEqual(status, 200)
        status, day = self.request("GET", "/api/events?date=2026-12-23")
        self.assertEqual(day, [])
        status, error = self.request("PATCH", f"/api/events/{daily['id']}?occurrence=2026-12-23", {"title": "x"})
        self.assertEqual(status, 400)
        self.assertIn("error", error)

    def test_export_free_slots_and_import(self) -> None:
        self.request("POST", "/api/events", {"title": "Call", "start": "2026-12-21T10:00", "end": "2026-12-21T11:00"})
        status, slots = self.request("GET", "/api/free-slots?start=2026-12-21&end=2026-12-21&min_minutes=120&day_start=09:00&day_end=13:00")
        self.assertEqual(status, 200)
        self.assertEqual([(slot["start"][11:], slot["end"][11:]) for slot in slots], [("11:00", "13:00")])
        status, export = self.request("GET", "/api/export")
        self.assertEqual((status, export["counts"]), (200, {"events": 1, "todos": 0}))
        status, result = self.request("POST", "/api/import", {"events": export["events"], "todos": [{"id": "t1", "title": "Imported"}]})
        self.assertEqual(status, 200)
        self.assertEqual((result["events"]["added"], result["todos"]["added"]), (0, 1))
        status, bad = self.request("POST", "/api/import", {"mode": "unknown"})
        self.assertEqual(status, 400)
        self.assertIn("error", bad)

    def test_search_endpoint(self) -> None:
        self.request("POST", "/api/events", {"title": "Dentist", "start": "2026-12-21T10:00", "notes": "Bring card"})
        self.request("POST", "/api/todos", {"title": "Send invoice", "notes": "Dentist bill"})
        status, result = self.request("GET", "/api/search?q=dentist")
        self.assertEqual(status, 200)
        self.assertEqual((len(result["events"]), len(result["todos"])), (1, 1))
        status, result = self.request("GET", "/api/search?q=")
        self.assertEqual((status, result), (200, {"events": [], "todos": []}))
        status, result = self.request("GET", "/api/search?q=nothing-matches")
        self.assertEqual((status, result), (200, {"events": [], "todos": []}))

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
