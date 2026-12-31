"""Consistent care records, atomic JSON snapshots and CSV interchange."""

from __future__ import annotations

import csv
import json
import os
import sys
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass, field, fields, replace
from datetime import date
from pathlib import Path

from .models import Entry, Plan, PlanKey, Plant, parse_date, plan_key, positive_int, record


VERSION = 1
MODELS = {"plant": Plant, "plan": Plan, "log": Entry}
COLUMNS = {kind: tuple(item.name for item in fields(model)) for kind, model in MODELS.items()}
CSV_FIELDS = ("type", *dict.fromkeys(name for names in COLUMNS.values() for name in names))
DATE_FIELDS = {"acquired", "start", "anchor", "snooze_until", "date", "due"}
OPTIONAL_DATES = {"acquired", "snooze_until"}


@dataclass
class Database:
    plants: dict[int, Plant] = field(default_factory=dict)
    plans: dict[PlanKey, Plan] = field(default_factory=dict)
    log: list[Entry] = field(default_factory=list)
    next_id: int = 1

    def get(self, plant_id: int) -> Plant:
        if plant_id not in self.plants:
            raise ValueError(f"no plant with id {plant_id}")
        return self.plants[plant_id]

    def get_plan(self, plant_id: int, task: str, label: str = "") -> Plan:
        self.get(plant_id)
        key = plan_key(plant_id, task, label)
        if key not in self.plans:
            raise ValueError(f"no {label or task!r} plan for plant {plant_id}")
        return self.plans[key]

    def add_plant(self, plant: Plant):
        if plant.id in self.plants:
            raise ValueError(f"duplicate plant id {plant.id}")
        self.plants[plant.id] = plant
        self.next_id = max(self.next_id, plant.id + 1)

    def add_plan(self, plan: Plan):
        self.get(plan.plant_id)
        if plan.key in self.plans:
            raise ValueError(f"duplicate plan for plant {plan.plant_id}: {plan.label or plan.task}")
        self.plans[plan.key] = plan

    def complete(self, plan: Plan, when: date, today: date, amount="", note="") -> Entry:
        if self.get(plan.plant_id).archived:
            raise ValueError("cannot record care for an archived plant")
        updated, entry = plan.complete(when, today, amount, note)
        self.plans[plan.key] = updated
        self.log.append(entry)
        return entry

    def remove_plan(self, plan: Plan):
        del self.plans[plan.key]
        self.log = [replace(entry, retired=True) if entry.key == plan.key else entry for entry in self.log]

    def remove_plant(self, plant_id: int):
        del self.plants[plant_id]
        self.plans = {key: plan for key, plan in self.plans.items() if plan.plant_id != plant_id}
        self.log = [entry for entry in self.log if entry.plant_id != plant_id]

    def validate(self):
        if type(self.next_id) is not int or self.next_id <= max(self.plants, default=0):
            raise ValueError("next_id must be a positive integer greater than all plant IDs")
        names = set()
        for key, plant in self.plants.items():
            if type(key) is not int or key != plant.id:
                raise ValueError("plant id does not match its key")
            if not plant.archived:
                if plant.name.casefold() in names:
                    raise ValueError(f"duplicate active plant name: {plant.name!r}")
                names.add(plant.name.casefold())

        anchors = {}
        for key, plan in self.plans.items():
            self.get(plan.plant_id)
            if key != plan.key:
                raise ValueError("plan does not match its key")
            anchors[key] = plan.start
        for entry in self.log:
            self.get(entry.plant_id)
            if entry.retired:
                continue
            plan = self.get_plan(entry.plant_id, entry.task, entry.label)
            previous = anchors[entry.key]
            if entry.label != plan.label or entry.date < previous or entry.due <= previous:
                raise ValueError(f"inconsistent log for plant {entry.plant_id}: {entry.label or entry.task}")
            anchors[entry.key] = entry.date
        for key, plan in self.plans.items():
            if plan.anchor != anchors[key]:
                raise ValueError(f"anchor does not match log for plant {plan.plant_id}: {plan.label or plan.task}")

    def rows(self):
        for plant_id in sorted(self.plants):
            yield "plant", record(self.plants[plant_id])
        for key in sorted(self.plans):
            yield "plan", record(self.plans[key])
        for entry in self.log:
            yield "log", record(entry)


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _insert(database: Database, kind: str, row: dict):
    if not isinstance(row, dict) or row.keys() != set(COLUMNS[kind]):
        raise ValueError(f"expected a {kind} object with all {kind} fields and no extras")
    for name in DATE_FIELDS.intersection(row):
        if name in OPTIONAL_DATES and row[name] is None:
            continue
        try:
            row[name] = parse_date(row[name])
        except ValueError as error:
            raise ValueError(f"{name}: {error}") from error
    if kind == "plant":
        database.add_plant(Plant(**row))
    elif kind == "plan":
        database.add_plan(Plan(**row))
    else:
        database.log.append(Entry(**row))


def _decode(data) -> Database:
    if not isinstance(data, dict) or data.keys() != {"version", "next_id", "plants", "plans", "log"}:
        raise ValueError("expected version, next_id, plants, plans and log")
    if type(data["version"]) is not int or data["version"] != VERSION:
        raise ValueError(f"unsupported version; expected {VERSION}")
    database = Database()
    for kind, section in (("plant", "plants"), ("plan", "plans"), ("log", "log")):
        if not isinstance(data[section], list):
            raise ValueError(f"{section} must be an array")
        for index, row in enumerate(data[section], 1):
            try:
                _insert(database, kind, row)
            except ValueError as error:
                raise ValueError(f"{kind} {index}: {error}") from error
    database.next_id = data["next_id"]
    database.validate()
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
    load_database(path)
    database.validate()
    data = {"version": VERSION, "next_id": database.next_id, "plants": [], "plans": [], "log": []}
    sections = {"plant": data["plants"], "plan": data["plans"], "log": data["log"]}
    for kind, row in database.rows():
        sections[kind].append(row)
    with _atomic_writer(path) as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write("\n")


def export_csv(path: Path, database: Database, db_path: Path, force: bool = False):
    if path.is_symlink():
        raise ValueError(f"refusing to replace a symlink: {path}")
    if path.resolve() == db_path.resolve() or (path.exists() and db_path.exists() and path.samefile(db_path)):
        raise ValueError("cannot export over the database")
    if path.exists() and not force:
        raise ValueError(f"refusing to overwrite {path}; use --force")
    database.validate()
    with _atomic_writer(path) as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
        writer.writeheader()
        for kind, row in database.rows():
            values = {name: str(value).lower() if type(value) is bool else value for name, value in row.items()}
            writer.writerow({"type": kind, **values})
        writer.writerow({"type": "next_id", "id": database.next_id})


def _csv_row(kind: str, row: dict) -> dict:
    if kind not in COLUMNS:
        raise ValueError(f"unknown CSV row type {kind!r}")
    if any(row[name] for name in row.keys() - set(COLUMNS[kind])):
        raise ValueError(f"unexpected fields on {kind} row")
    result = {}
    for name in COLUMNS[kind]:
        value = row[name]
        if name in ("id", "plant_id", "interval"):
            try:
                value = positive_int(value)
            except ValueError as error:
                raise ValueError(f"{name}: {error}") from error
        elif name in ("archived", "enabled", "retired"):
            if value not in ("true", "false"):
                raise ValueError(f"{name} must be true or false")
            value = value == "true"
        elif name in OPTIONAL_DATES and not value:
            value = None
        result[name] = value
    return result


def _read_csv(reader, today: date) -> Database:
    header = next(reader, [])
    if sorted(header) != sorted(CSV_FIELDS):
        raise ValueError(f"invalid CSV header; expected {', '.join(CSV_FIELDS)}")
    incoming = Database()
    counter = None
    for values in reader:
        if len(values) != len(header):
            raise ValueError(f"expected {len(header)} columns")
        row = dict(zip(header, values))
        kind = row.pop("type")
        if kind == "next_id":
            number = row.pop("id")
            if counter is not None or any(row.values()):
                raise ValueError("expected one next_id row with only an id")
            counter = positive_int(number)
            continue
        _insert(incoming, kind, _csv_row(kind, row))
        if kind == "log" and incoming.log[-1].date > today:
            raise ValueError("done date cannot be in the future")
    if counter is not None:
        incoming.next_id = counter
    incoming.validate()
    return incoming


def import_csv(path: Path, database: Database, today: date) -> Database:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle, strict=True)
        previous_limit = csv.field_size_limit(sys.maxsize)
        try:
            incoming = _read_csv(reader, today)
        except (ValueError, csv.Error, RecursionError) as error:
            raise ValueError(f"CSV line {reader.line_num}: {error}") from error
        finally:
            csv.field_size_limit(previous_limit)
    merged = Database(database.plants.copy(), database.plans.copy(), database.log + incoming.log,
                      max(database.next_id, incoming.next_id))
    for plant in incoming.plants.values():
        merged.add_plant(plant)
    for plan in incoming.plans.values():
        merged.add_plan(plan)
    merged.validate()
    return merged
