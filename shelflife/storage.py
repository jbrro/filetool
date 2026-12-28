"""Validated versioned inventory snapshots and atomic CSV interchange."""

from __future__ import annotations

import csv
import json
import os
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from .models import Event, Item, parse_date, parse_decimal, positive_int, positive_quantity, text


VERSION = 1
CSV_FIELDS = (
    "id", "name", "location", "category", "quantity", "unit", "expiry", "opened", "use_within_days",
    "price", "low_threshold", "note", "added", "status", "history",
)


@dataclass
class Database:
    items: dict[int, Item] = field(default_factory=dict)
    next_id: int = 1

    def insert(self, item: Item):
        if item.id in self.items:
            raise ValueError(f"duplicate item id {item.id}")
        self.items[item.id] = item
        self.next_id = max(self.next_id, item.id + 1)


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _history(records) -> tuple[Event, ...]:
    if not isinstance(records, list):
        raise ValueError("history must be an array")
    events = []
    for event in records:
        if not isinstance(event, dict) or event.keys() != {"date", "kind", "quantity"}:
            raise ValueError("each history event needs date, kind and quantity")
        events.append(Event(parse_date(event["date"]), event["kind"], positive_quantity(event["quantity"])))
    return tuple(events)


def _load_item(record: dict) -> Item:
    return Item(
        id=record["id"], name=text(record["name"], "name"), added=parse_date(record["added"]),
        location=text(record["location"], "location").casefold(),
        category=text(record["category"], "category", optional=True),
        quantity=parse_decimal(record["quantity"], "quantity"), unit=text(record["unit"], "unit"),
        expiry=parse_date(record["expiry"]) if record["expiry"] is not None else None,
        opened=parse_date(record["opened"]) if record["opened"] is not None else None,
        use_within_days=record["use_within_days"],
        price=parse_decimal(record["price"], "price") if record["price"] is not None else None,
        low_threshold=parse_decimal(record["low_threshold"], "low threshold")
        if record["low_threshold"] is not None else None,
        note=record["note"], history=_history(record["history"]),
    )


def _decode(data: dict) -> Database:
    if not isinstance(data, dict) or data.keys() != {"version", "next_id", "items"}:
        raise ValueError("expected version, next_id and items")
    if type(data["version"]) is not int or data["version"] != VERSION:
        raise ValueError(f"unsupported version; expected {VERSION}")
    if not isinstance(data["items"], list):
        raise ValueError("items must be an array")
    database = Database()
    for index, record in enumerate(data["items"], 1):
        try:
            if not isinstance(record, dict) or record.keys() != set(CSV_FIELDS):
                raise ValueError("expected an item object with all inventory fields")
            item = _load_item(record)
            if item.record() != record:
                raise ValueError("inconsistent status or noncanonical item data")
            database.insert(item)
        except ValueError as error:
            raise ValueError(f"item {index}: {error}") from error
    if type(data["next_id"]) is not int or data["next_id"] < database.next_id:
        raise ValueError("next_id must be a positive integer greater than all item IDs")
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
    data = {
        "version": VERSION,
        "next_id": database.next_id,
        "items": [item.record() for item in database.items.values()],
    }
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
        for item in database.items.values():
            row = item.record()
            row["history"] = json.dumps(row["history"], ensure_ascii=False, separators=(",", ":"))
            writer.writerow(row)


def _csv_item(row: dict, next_id: int, today: date) -> Item:
    record = {
        "id": positive_int(row["id"]) if row.get("id") else next_id,
        "name": row["name"], "location": row.get("location") or "pantry",
        "category": row.get("category", ""), "quantity": row["quantity"], "unit": row.get("unit") or "pcs",
        "expiry": row.get("expiry") or None, "opened": row.get("opened") or None,
        "use_within_days": positive_int(row["use_within_days"]) if row.get("use_within_days") else None,
        "price": row.get("price") or None, "low_threshold": row.get("low_threshold") or None,
        "note": row.get("note", ""), "added": row.get("added") or today.isoformat(),
        "history": json.loads(row.get("history") or "[]", object_pairs_hook=_unique_keys),
    }
    item = _load_item(record)
    if row.get("status") and row["status"] != item.status:
        raise ValueError("status does not match quantity and history")
    return item


def import_csv(path: Path, database: Database, today: date) -> Database:
    merged = Database(database.items.copy(), database.next_id)
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle, strict=True)
        header = next(reader, [])
        if (not {"name", "quantity"}.issubset(header) or len(header) != len(set(header))
                or not set(header).issubset(CSV_FIELDS)):
            raise ValueError(f"invalid CSV header; need name, quantity; allowed: {', '.join(CSV_FIELDS)}")
        for fields in reader:
            if len(fields) != len(header):
                raise ValueError(f"CSV line {reader.line_num}: expected {len(header)} columns")
            try:
                merged.insert(_csv_item(dict(zip(header, fields)), merged.next_id, today))
            except (ValueError, RecursionError) as error:
                raise ValueError(f"CSV line {reader.line_num}: {error}") from error
    return merged
