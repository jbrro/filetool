"""Consistent gift collections, atomic JSON snapshots and lossless CSV."""

from __future__ import annotations

import csv
import json
import os
import sys
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass, field, fields
from datetime import date
from pathlib import Path

from .models import Gift, Idea, Occasion, Person, number, parse_date, record, similar_title


VERSION = 1
MODELS = {"person": Person, "occasion": Occasion, "idea": Idea, "gift": Gift}
SECTIONS = {"person": "people", "occasion": "occasions", "idea": "ideas", "gift": "history"}
COUNTERS = ("next_person_id", "next_idea_id")
COLUMNS = {kind: tuple(item.name for item in fields(model)) for kind, model in MODELS.items()}
COLUMNS["counters"] = COUNTERS
CSV_FIELDS = ("type", *dict.fromkeys(name for names in COLUMNS.values() for name in names))


@dataclass
class Database:
    people: dict[int, Person] = field(default_factory=dict)
    occasions: dict[tuple[int, str], Occasion] = field(default_factory=dict)
    ideas: dict[int, Idea] = field(default_factory=dict)
    history: dict[int, Gift] = field(default_factory=dict)
    next_person_id: int = 1
    next_idea_id: int = 1

    def person(self, name: str) -> Person:
        for person in self.people.values():
            if person.name.casefold() == name.casefold():
                return person
        raise ValueError(f"unknown person {name!r}")

    def idea(self, idea_id: int) -> Idea:
        if idea_id not in self.ideas:
            raise ValueError(f"unknown idea id {idea_id}")
        return self.ideas[idea_id]

    def events(self):
        for person in self.people.values():
            if person.birthday:
                yield person.birthday_occasion()
        yield from self.occasions.values()

    def remove(self, person_id: int):
        del self.people[person_id]
        self.occasions = {key: event for key, event in self.occasions.items() if event.person_id != person_id}
        for idea in list(self.ideas.values()):
            if idea.person_id == person_id:
                del self.ideas[idea.id]
                self.history.pop(idea.id, None)

    def warnings(self, idea: Idea) -> list[str]:
        warnings = []
        for gift in self.history.values():
            old = self.ideas[gift.idea_id]
            if old.person_id == idea.person_id and similar_title(idea.title, old.title):
                name = self.people[idea.person_id].name
                warnings.append(f"Possible repeat: already gave {old.title!r} to {name} "
                                f"on {gift.given_on} ({gift.occasion}).")
        return warnings

    def validate(self, today: date):
        for name, items in (("next_person_id", self.people), ("next_idea_id", self.ideas)):
            counter = getattr(self, name)
            if type(counter) is not int or counter <= max(items, default=0):
                raise ValueError(f"{name} must exceed every existing ID and be positive")
        names = set()
        for key, person in self.people.items():
            if key != person.id:
                raise ValueError("person id does not match its key")
            if person.name.casefold() in names:
                raise ValueError(f"duplicate person name {person.name!r}")
            names.add(person.name.casefold())
            if len(person.birthday) == 10 and parse_date(person.birthday) > today:
                raise ValueError("birthday with a birth year cannot be in the future")
        for key, event in self.occasions.items():
            if event.person_id not in self.people:
                raise ValueError(f"unknown person id {event.person_id} on occasion")
            if key != event.key or event.label.casefold() == "birthday":
                raise ValueError("invalid occasion key; birthday is reserved for the person's birthday")
        for event in self.events():
            if event.lead >= today.toordinal():
                observed = next(event.dates(today), None)
                if observed:
                    event.buy_by(observed)
        for key, idea in self.ideas.items():
            if key != idea.id or idea.person_id not in self.people:
                raise ValueError(f"invalid idea id or unknown person id {idea.person_id} on idea {idea.id}")
            if idea.bought_on and idea.bought_on > today:
                raise ValueError("purchase date cannot be in the future")
            if (idea.status == "given") != (idea.id in self.history):
                raise ValueError(f"given status and history disagree for idea {idea.id}")
        for key, gift in self.history.items():
            idea = self.idea(gift.idea_id)
            if key != gift.idea_id:
                raise ValueError("gift idea id does not match its key")
            if gift.given_on > today:
                raise ValueError("given date cannot be in the future")
            if idea.bought_on and gift.given_on < idea.bought_on:
                raise ValueError("given date cannot be before purchase")

    def snapshot(self) -> dict:
        data = {"version": VERSION, "next_person_id": self.next_person_id, "next_idea_id": self.next_idea_id}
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


def _insert(database: Database, kind: str, row: dict):
    if not isinstance(row, dict) or row.keys() != set(COLUMNS[kind]):
        raise ValueError(f"expected exactly the fields of a {kind} record")
    for name in ("bought_on", "given_on"):
        if name in row and row[name] is not None:
            row[name] = parse_date(row[name])
    item = MODELS[kind](**row)
    if kind == "occasion":
        key = item.key
    elif kind == "gift":
        key = item.idea_id
    else:
        key = item.id
    items = getattr(database, SECTIONS[kind])
    if key in items:
        raise ValueError(f"duplicate {kind} key {key!r}")
    items[key] = item


def _decode(data, today: date) -> Database:
    if not isinstance(data, dict) or data.keys() != {"version", *COUNTERS, *SECTIONS.values()}:
        raise ValueError("expected version, both ID counters, people, occasions, ideas and history")
    if type(data["version"]) is not int or data["version"] != VERSION:
        raise ValueError(f"unsupported version; expected {VERSION}")
    database = Database(next_person_id=data["next_person_id"], next_idea_id=data["next_idea_id"])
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
    except (ValueError, RecursionError) as error:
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
        json.dump(database.snapshot(), handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write("\n")


def export_csv(path: Path, database: Database, db_path: Path, force: bool = False):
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
                if kind == "person":
                    row["archived"] = str(row["archived"]).lower()
                writer.writerow({"type": kind, **row})
        writer.writerow({"type": "counters", **{key: data[key] for key in COUNTERS}})


def _csv_row(kind: str, row: dict) -> dict:
    if kind not in COLUMNS:
        raise ValueError(f"unknown CSV row type {kind!r}")
    if any(row[name] for name in row.keys() - set(COLUMNS[kind])):
        raise ValueError(f"unexpected fields on {kind} row")
    result = {}
    for name in COLUMNS[kind]:
        value = row[name]
        if name == "archived":
            if value not in ("true", "false"):
                raise ValueError("archived must be true or false")
            value = value == "true"
        elif name == "bought_on" and not value:
            value = None
        elif name.endswith("_cents") and not value and name != "actual_cents":
            value = None
        elif name in ("id", "lead", "birthday_lead") or name.endswith(("_id", "_cents")):
            try:
                value = number(value)
            except ValueError as error:
                raise ValueError(f"{name}: {error}") from error
        result[name] = value
    return result


def _read_csv(reader, today: date) -> Database:
    header = next(reader, [])
    if sorted(header) != sorted(CSV_FIELDS):
        raise ValueError(f"invalid CSV header; expected {', '.join(CSV_FIELDS)}")
    incoming = Database()
    counters = None
    for values in reader:
        if len(values) != len(header):
            raise ValueError(f"expected {len(header)} columns")
        row = dict(zip(header, values))
        kind = row.pop("type")
        parsed = _csv_row(kind, row)
        if kind == "counters":
            if counters is not None:
                raise ValueError("duplicate counters row")
            counters = parsed
        else:
            _insert(incoming, kind, parsed)
    if counters is None:
        raise ValueError("missing counters row")
    incoming.next_person_id = counters["next_person_id"]
    incoming.next_idea_id = counters["next_idea_id"]
    incoming.validate(today)
    return incoming


def import_csv(path: Path, database: Database, today: date) -> Database:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle, strict=True)
        previous_limit = csv.field_size_limit(sys.maxsize)
        try:
            incoming = _read_csv(reader, today)
        except (ValueError, csv.Error) as error:
            raise ValueError(f"CSV line {reader.line_num}: {error}") from error
        finally:
            csv.field_size_limit(previous_limit)
    for section in SECTIONS.values():
        existing = getattr(database, section)
        additions = getattr(incoming, section)
        if existing.keys() & additions.keys():
            raise ValueError(f"duplicate keys in {section}; import does not renumber IDs")
        additions.update(existing)
    incoming.next_person_id = max(incoming.next_person_id, database.next_person_id)
    incoming.next_idea_id = max(incoming.next_idea_id, database.next_idea_id)
    incoming.validate(today)
    return incoming
