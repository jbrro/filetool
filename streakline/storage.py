"""Strict versioned snapshots and flat, atomic CSV interchange."""

from __future__ import annotations

import csv
import json
import os
import sys
import tempfile
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

from .models import Checkin, Habit, parse_date, parse_name, parse_schedule, positive_int


VERSION = 1
HABIT_FIELDS = ("id", "name", "started", "schedule", "target_per_week", "notes", "archived")
CSV_FIELDS = ("type", *HABIT_FIELDS, "date", "count", "note")


class Database:
    def __init__(self):
        self.habits: dict[int, Habit] = {}
        self._names: dict[str, int] = {}
        self.next_id = 1

    def get(self, reference: str) -> Habit:
        reference = reference.strip()
        if reference.isascii() and reference.isdigit():
            habit_id = int(reference)
        else:
            habit_id = self._names.get(reference.casefold())
        if habit_id not in self.habits:
            raise ValueError(f"no habit matching {reference!r}")
        return self.habits[habit_id]

    def insert(self, habit: Habit):
        if habit.id in self.habits:
            raise ValueError(f"duplicate habit id {habit.id}")
        self._store(habit)
        self.next_id = max(self.next_id, habit.id + 1)

    def update(self, habit: Habit):
        if habit.id not in self.habits:
            raise ValueError(f"no habit with id {habit.id}")
        self._store(habit)

    def _store(self, habit: Habit):
        key = habit.name.casefold()
        if key in self._names and self._names[key] != habit.id:
            raise ValueError(f"duplicate habit name {habit.name!r}")
        if habit.id in self.habits:
            self.delete(habit.id)
        self._names[key] = habit.id
        self.habits[habit.id] = habit

    def delete(self, habit_id: int):
        habit = self.habits.pop(habit_id)
        del self._names[habit.name.casefold()]

    def ordered(self) -> list[Habit]:
        return [self.habits[key] for key in sorted(self.habits)]


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _decode_habit(record) -> Habit:
    if not isinstance(record, dict) or record.keys() != {*HABIT_FIELDS, "checkins"}:
        raise ValueError("expected a habit object with all habit fields and checkins")
    if not isinstance(record["checkins"], list):
        raise ValueError("checkins must be an array")
    entries = []
    for entry in record["checkins"]:
        if not isinstance(entry, dict) or entry.keys() != {"date", "count", "note", "skipped"}:
            raise ValueError("each check-in needs date, count, note and skipped")
        entries.append(Checkin(parse_date(entry["date"]), entry["count"], entry["note"], entry["skipped"]))
    return Habit(
        record["id"], record["name"], parse_date(record["started"]), record["schedule"],
        record["target_per_week"], record["notes"], record["archived"], tuple(entries),
    )


def _decode(data) -> Database:
    if not isinstance(data, dict) or data.keys() != {"version", "next_id", "habits"}:
        raise ValueError("expected version, next_id and habits")
    if type(data["version"]) is not int or data["version"] != VERSION:
        raise ValueError(f"unsupported version; expected {VERSION}")
    if not isinstance(data["habits"], list):
        raise ValueError("habits must be an array")
    database = Database()
    for index, record in enumerate(data["habits"], 1):
        try:
            database.insert(_decode_habit(record))
        except ValueError as error:
            raise ValueError(f"habit {index}: {error}") from error
    if type(data["next_id"]) is not int or data["next_id"] < database.next_id:
        raise ValueError("next_id must be a positive integer greater than all habit IDs")
    database.next_id = data["next_id"]
    return database


def load_database(path: Path) -> Database:
    if path.is_symlink():
        raise ValueError(f"refusing to use a symlink as a database: {path}")
    try:
        with path.open(encoding="utf-8") as handle:
            return _decode(json.load(handle, object_pairs_hook=_unique_keys))
    except FileNotFoundError:
        return Database()
    except (ValueError, RecursionError) as error:
        raise ValueError(f"invalid database {path}: {error}") from error


@contextmanager
def _atomic_writer(path: Path):
    if path.is_symlink():
        raise ValueError(f"refusing to replace a symlink: {path}")
    handle = tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", newline="", dir=path.parent,
        prefix=f".{path.name}.", suffix=".tmp", delete=False,
    )
    temporary = Path(handle.name)
    try:
        with handle:
            yield handle
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def write_database(path: Path, database: Database):
    data = {"version": VERSION, "next_id": database.next_id,
            "habits": [habit.record() for habit in database.ordered()]}
    with _atomic_writer(path) as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def export_csv(path: Path, database: Database, db_path: Path, force: bool):
    if path.is_symlink():
        raise ValueError(f"refusing to replace a symlink: {path}")
    if path.resolve() == db_path.resolve() or (path.exists() and db_path.exists() and path.samefile(db_path)):
        raise ValueError("cannot export over the database")
    if path.exists() and not force:
        raise ValueError(f"refusing to overwrite {path}; use --force")
    with _atomic_writer(path) as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
        writer.writeheader()
        for habit in database.ordered():
            row = habit.record()
            entries = row.pop("checkins")
            row["archived"] = str(habit.archived).lower()
            writer.writerow({"type": "habit", **row})
            for entry in entries:
                kind = "skip" if entry.pop("skipped") else "check"
                writer.writerow({"type": kind, "id": habit.id, **entry})
        if database.next_id > max(database.habits, default=0) + 1:
            writer.writerow({"type": "next_id", "id": database.next_id})


def _csv_habit(row: dict, habit_id: int) -> Habit:
    if row["archived"] not in ("true", "false"):
        raise ValueError("archived must be true or false")
    if bool(row["schedule"]) == bool(row["target_per_week"]):
        raise ValueError("supply exactly one of schedule and target_per_week")
    return Habit(
        habit_id, parse_name(row["name"]), parse_date(row["started"]),
        parse_schedule(row["schedule"]) if row["schedule"] else None,
        positive_int(row["target_per_week"]) if row["target_per_week"] else None,
        row["notes"], row["archived"] == "true",
    )


def _read_csv(reader) -> Database:
    header = next(reader, [])
    if sorted(header) != sorted(CSV_FIELDS):
        raise ValueError(f"invalid CSV header; expected {', '.join(CSV_FIELDS)}")
    incoming = Database()
    entries = {}
    counter = None
    for fields in reader:
        if len(fields) != len(header):
            raise ValueError(f"expected {len(header)} columns")
        row = dict(zip(header, fields))
        kind = row.pop("type")
        habit_id = positive_int(row.pop("id"))
        if kind == "habit":
            if row["date"] or row["count"] or row["note"]:
                raise ValueError("unexpected check-in fields on habit row")
            incoming.insert(_csv_habit(row, habit_id))
            entries[habit_id] = {}
        elif kind in ("check", "skip"):
            if any(row[key] for key in HABIT_FIELDS[1:]):
                raise ValueError("unexpected habit fields on check-in row")
            if habit_id not in entries:
                raise ValueError(f"expected a preceding habit row for id {habit_id}")
            when = parse_date(row["date"])
            if when < incoming.habits[habit_id].started or when in entries[habit_id]:
                raise ValueError(f"duplicate or pre-start date {when} for habit {habit_id}")
            if kind == "skip" and row["count"] != "0":
                raise ValueError("skip count must be zero")
            count = 0 if kind == "skip" else positive_int(row["count"])
            entries[habit_id][when] = Checkin(when, count, row["note"], kind == "skip")
        elif kind == "next_id":
            if counter is not None or any(row.values()):
                raise ValueError("expected one next_id row with only an id")
            counter = habit_id
        else:
            raise ValueError(f"unknown row type {kind!r}")
    if counter is not None:
        if counter < incoming.next_id:
            raise ValueError("next_id must be greater than all imported IDs")
        incoming.next_id = counter
    for habit in incoming.ordered():
        incoming.update(replace(habit, checkins=tuple(entries[habit.id].values())))
    return incoming


def import_csv(path: Path, database: Database) -> Database:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle, strict=True)
        previous_limit = csv.field_size_limit(sys.maxsize)
        try:
            incoming = _read_csv(reader)
        except (ValueError, csv.Error) as error:
            raise ValueError(f"CSV line {reader.line_num}: {error}") from error
        finally:
            csv.field_size_limit(previous_limit)
    merged = Database()
    for source in (database, incoming):
        for habit in source.ordered():
            merged.insert(habit)
    merged.next_id = max(database.next_id, incoming.next_id)
    return merged
