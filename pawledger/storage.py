"""Household records, cross-record invariants and atomic snapshot interchange."""

from __future__ import annotations

import csv
import json
import os
import sys
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from pathlib import Path

from .models import Completion, Dose, Medication, Pet, Task, Visit, Weight, number, parse_date, record, schema


VERSION = 1
MODELS = {"pet": Pet, "medication": Medication, "dose": Dose, "task": Task,
          "completion": Completion, "visit": Visit, "weight": Weight}
SECTIONS = {kind: kind + "s" for kind in MODELS}
COLLECTIONS = {model: SECTIONS[kind] for kind, model in MODELS.items()}
CSV_FIELDS = ("type", *dict.fromkeys(name for model in MODELS.values() for name in schema(model)))


class DoubleDoseError(ValueError):
    """An existing administration needs explicit acknowledgement."""


def _named(items, kind, name, pet_id=None):
    for item in items.values():
        if (pet_id is None or item.pet_id == pet_id) and item.name.casefold() == name.casefold():
            return item
    raise ValueError(f"unknown {kind} {name!r}")


@dataclass
class Database:
    next_id: int = 1
    pets: dict[int, Pet] = field(default_factory=dict)
    medications: dict[int, Medication] = field(default_factory=dict)
    doses: dict[int, Dose] = field(default_factory=dict)
    tasks: dict[int, Task] = field(default_factory=dict)
    completions: dict[int, Completion] = field(default_factory=dict)
    visits: dict[int, Visit] = field(default_factory=dict)
    weights: dict[int, Weight] = field(default_factory=dict)

    def pet(self, name: str) -> Pet:
        return _named(self.pets, "pet", name)

    def medication(self, pet_id: int, name: str) -> Medication:
        return _named(self.medications, "medication", name, pet_id)

    def task(self, pet_id: int, name: str) -> Task:
        return _named(self.tasks, "task", name, pet_id)

    def add(self, model, *args, **kwargs):
        item = model(self.next_id, *args, **kwargs)
        getattr(self, COLLECTIONS[model])[item.id] = item
        self.next_id += 1
        return item

    def remove(self, pet_id: int):
        del self.pets[pet_id]
        for model, section in COLLECTIONS.items():
            if model is not Pet:
                rows = getattr(self, section)
                setattr(self, section, {key: row for key, row in rows.items() if row.pet_id != pet_id})

    def last_done(self) -> dict[int, date]:
        latest = {}
        for entry in self.completions.values():
            latest[entry.task_id] = max(entry.date, latest.get(entry.task_id, date.min))
        return latest

    def complete(self, task: Task, when: date, today: date, who="", note="") -> Completion:
        if not task.start <= when <= today:
            raise ValueError("completion date cannot precede task start or be in the future")
        entry = self.add(Completion, task.pet_id, task.id, when, who, note)
        if task.snooze_until and when == self.last_done()[task.id]:
            self.tasks[task.id] = replace(task, snooze_until=None)
        return entry

    def snooze(self, task: Task, today: date, days: int) -> Task:
        due = task.due(self.last_done().get(task.id))
        updated = replace(task, snooze_until=max(today, due) + timedelta(days=days))
        self.tasks[task.id] = updated
        return updated

    def log_dose(self, med: Medication, when: date, today: date, slot: int, status: str,
                 time="", who="", note="", reason="", force=False) -> tuple[Dose, list[str]]:
        med = self.medications[med.id]
        if when > today:
            raise ValueError("dose date cannot be in the future")
        med.check_date(when)
        target = med.slot_time(slot)
        if target and time > target and status == "given":
            status = "late"
        warnings = []
        previous = next((entry for entry in self.doses.values()
                         if entry.key == (med.id, when, slot) and entry.given), None)
        if previous:
            message = (f"Possible double dose: {self.pets[med.pet_id].name} / {med.name} already given "
                       f"on {when}, slot {slot} (#{previous.id}, {previous.who or 'unknown'}, {previous.time or '-'}).")
            if status == "skipped":
                raise ValueError(message + " Cannot skip a given dose.")
            if not force:
                raise DoubleDoseError(message + " Use --force to record another administration.")
            warnings.append(message)
        debited = 0 if status == "skipped" else min(med.supply_milli or 0, med.dose_milli)
        entry = self.add(Dose, med.pet_id, med.id, when, slot, status, time, who, note, reason,
                         debited, previous is not None)
        if entry.given and med.supply_milli is not None:
            updated = replace(med, supply_milli=med.supply_milli - debited)
            self.medications[med.id] = updated
            if updated.supply_status == "out":
                warnings.append(f"{med.name}: out of supply; refill needed.")
            elif updated.supply_status == "low":
                warnings.append(f"{med.name}: low supply; refill needed.")
        return entry, warnings

    def undo_dose(self, entry_id: int) -> Dose:
        if entry_id not in self.doses:
            raise ValueError(f"unknown dose id {entry_id}")
        entry = self.doses.pop(entry_id)
        med = self.medications[entry.medication_id]
        if entry.debited_milli:
            self.medications[med.id] = replace(med, supply_milli=med.supply_milli + entry.debited_milli)
        return entry

    def validate(self, today: date):
        ids = set()
        names = set()
        for kind, model in MODELS.items():
            for key, item in getattr(self, SECTIONS[kind]).items():
                if type(item) is not model or type(key) is not int or key != item.id:
                    raise ValueError(f"invalid {kind} record or key")
                if key in ids:
                    raise ValueError(f"duplicate id {key}")
                ids.add(key)
                if model is not Pet and item.pet_id not in self.pets:
                    raise ValueError(f"unknown pet id {item.pet_id} on {kind} {key}")
                if model in (Pet, Medication, Task):
                    identity = (kind, getattr(item, "pet_id", None), item.name.casefold())
                    if identity in names:
                        raise ValueError(f"duplicate {kind} name {item.name!r}")
                    names.add(identity)
                if model in (Dose, Completion, Weight) and item.date > today:
                    raise ValueError(f"{kind} date cannot be in the future")
        if type(self.next_id) is not int or self.next_id <= max(ids, default=0):
            raise ValueError("next_id must be a positive integer greater than every ID")
        for pet in self.pets.values():
            if pet.birthdate and pet.birthdate > today:
                raise ValueError("birthdate cannot be in the future")
        for med in self.medications.values():
            if med.pauses and med.pauses[-1] > today:
                raise ValueError("medication pause or restart cannot be in the future")
        given = set()
        for entry in sorted(self.doses.values(), key=lambda dose: dose.id):
            med = self.medications.get(entry.medication_id)
            if not med or med.pet_id != entry.pet_id:
                raise ValueError(f"unknown medication for dose {entry.id}")
            med.check_date(entry.date, historical=True)
            target = med.slot_time(entry.slot)
            if target and entry.time > target and entry.status == "given":
                raise ValueError(f"dose {entry.id} after its scheduled time must be late")
            if entry.debited_milli > med.dose_milli or (med.supply_milli is None and entry.debited_milli):
                raise ValueError(f"invalid supply debit on dose {entry.id}")
            if entry.key in given and not entry.forced:
                raise ValueError(f"dose {entry.id} conflicts with an earlier given dose")
            if entry.given:
                given.add(entry.key)
        for entry in self.completions.values():
            task = self.tasks.get(entry.task_id)
            if not task or task.pet_id != entry.pet_id:
                raise ValueError(f"unknown task for completion {entry.id}")
            if entry.date < task.start:
                raise ValueError("completion precedes task start")
        latest = self.last_done()
        for task in self.tasks.values():
            task.due(latest.get(task.id))
        for visit in self.visits.values():
            if visit.status == "done" and visit.date > today:
                raise ValueError("cannot mark a future visit done")

    def snapshot(self):
        data = {"version": VERSION, "next_id": self.next_id}
        for section in SECTIONS.values():
            items = getattr(self, section)
            data[section] = [record(items[key]) for key in sorted(items)]
        return data


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _parse_value(value, kind, optional, from_csv):
    if optional and (value is None or (from_csv and value == "")):
        return None
    if kind is date:
        return parse_date(value)
    if kind == tuple[date, ...]:
        if from_csv:
            value = value.split(",") if value else []
        if not isinstance(value, list):
            raise ValueError("expected an array of dates")
        return tuple(parse_date(day) for day in value)
    if from_csv and kind is bool:
        if value not in ("true", "false"):
            raise ValueError("expected true or false")
        return value == "true"
    if from_csv and kind is int:
        return number(value)
    return value


def _insert(database, kind, row, from_csv=False):
    model = MODELS[kind]
    columns = schema(model)
    if not isinstance(row, dict) or row.keys() != columns.keys():
        raise ValueError(f"expected exactly the fields of a {kind} record")
    values = {}
    for name, (hint, optional) in columns.items():
        try:
            values[name] = _parse_value(row[name], hint, optional, from_csv)
        except ValueError as error:
            raise ValueError(f"{name}: {error}") from error
    item = model(**values)
    items = getattr(database, SECTIONS[kind])
    if item.id in items:
        raise ValueError(f"duplicate {kind} id {item.id}")
    items[item.id] = item


def _decode(data, today: date) -> Database:
    if not isinstance(data, dict) or data.keys() != {"version", "next_id", *SECTIONS.values()}:
        raise ValueError("expected version, next_id and all seven record arrays")
    if type(data["version"]) is not int or data["version"] != VERSION:
        raise ValueError(f"unsupported version; expected {VERSION}")
    database = Database(next_id=data["next_id"])
    for kind, section in SECTIONS.items():
        if not isinstance(data[section], list):
            raise ValueError(f"{section} must be an array")
        for index, row in enumerate(data[section], 1):
            try:
                _insert(database, kind, row)
            except ValueError as error:
                raise ValueError(f"{kind} {index}: {error}") from error
    database.validate(today)
    return database


def load_database(path: Path, today: date) -> Database:
    if path.is_symlink():
        raise ValueError(f"refusing to use a symlink as a database: {path}")
    try:
        with path.open(encoding="utf-8") as handle:
            return _decode(json.load(handle, object_pairs_hook=_unique_keys), today)
    except FileNotFoundError:
        return Database()
    except (ValueError, RecursionError, OverflowError) as error:
        raise ValueError(f"invalid database {path}: {error}") from error


@contextmanager
def _atomic_writer(path: Path):
    if path.is_symlink():
        raise ValueError(f"refusing to replace a symlink: {path}")
    handle = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="", dir=path.parent,
                                         prefix=f".{path.name}.", suffix=".tmp", delete=False)
    temporary = Path(handle.name)
    try:
        with handle:
            yield handle
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def write_database(path: Path, database: Database, today: date):
    load_database(path, today)
    database.validate(today)
    with _atomic_writer(path) as handle:
        json.dump(database.snapshot(), handle, ensure_ascii=False, allow_nan=False, indent=2)
        handle.write("\n")


def export_csv(path: Path, database: Database, db_path: Path, force=False):
    if path.is_symlink():
        raise ValueError(f"refusing to replace a symlink: {path}")
    if path.resolve() == db_path.resolve() or (path.exists() and db_path.exists() and path.samefile(db_path)):
        raise ValueError("cannot export over the database")
    if path.exists() and not force:
        raise ValueError(f"refusing to overwrite {path}; use --force")
    data = database.snapshot()
    with _atomic_writer(path) as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
        writer.writeheader()
        for kind, section in SECTIONS.items():
            for row in data[section]:
                for name, value in row.items():
                    if isinstance(value, bool):
                        row[name] = str(value).lower()
                    elif isinstance(value, list):
                        row[name] = ",".join(value)
                writer.writerow({"type": kind, **row})
        writer.writerow({"type": "next_id", "id": database.next_id})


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
        if kind not in MODELS and kind != "next_id":
            raise ValueError(f"unknown CSV row type {kind!r}")
        columns = {"id"} if kind == "next_id" else schema(MODELS[kind]).keys()
        if any(row[name] for name in row.keys() - columns):
            raise ValueError(f"unexpected fields on {kind} row")
        if kind == "next_id":
            if counter is not None:
                raise ValueError("duplicate next_id row")
            counter = number(row["id"])
        else:
            _insert(incoming, kind, {name: row[name] for name in columns}, from_csv=True)
    if counter is None:
        raise ValueError("missing next_id row")
    incoming.next_id = counter
    incoming.validate(today)
    return incoming


def import_csv(path: Path, database: Database, today: date) -> Database:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle, strict=True)
        previous_limit = csv.field_size_limit(sys.maxsize)
        try:
            incoming = _read_csv(reader, today)
        except (ValueError, csv.Error, OverflowError) as error:
            raise ValueError(f"CSV line {reader.line_num}: {error}") from error
        finally:
            csv.field_size_limit(previous_limit)
    for section in SECTIONS.values():
        existing = getattr(database, section)
        additions = getattr(incoming, section)
        if additions.keys() & existing.keys():
            raise ValueError(f"duplicate IDs in {section}; import does not renumber IDs")
        additions.update(existing)
    incoming.next_id = max(incoming.next_id, database.next_id)
    incoming.validate(today)
    return incoming
