"""Validated snapshots, atomic writes and self-contained CSV transfers."""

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

from .models import Observation, Product, ShoppingItem, parse_date, positive_int, record, validate_integer


VERSION = 1
MODELS = {"product": Product, "observation": Observation, "item": ShoppingItem}
SECTIONS = {"product": "products", "observation": "observations", "item": "shopping"}
COUNTERS = ("next_product_id", "next_observation_id")
COLUMNS = {kind: tuple(column.name for column in fields(model)) for kind, model in MODELS.items()}
COLUMNS["counters"] = COUNTERS
CSV_FIELDS = ("type", *dict.fromkeys(key for columns in COLUMNS.values() for key in columns))


@dataclass
class Database:
    products: dict[int, Product] = field(default_factory=dict)
    observations: dict[int, Observation] = field(default_factory=dict)
    shopping: dict[int, ShoppingItem] = field(default_factory=dict)
    next_product_id: int = 1
    next_observation_id: int = 1

    def product(self, name: str) -> Product:
        for product in self.products.values():
            if product.name.casefold() == name.casefold():
                return product
        raise ValueError(f"unknown product {name!r}")

    def history(self, product_id: int) -> list[Observation]:
        return sorted((row for row in self.observations.values() if row.product_id == product_id),
                      key=lambda row: row.order)

    def remove(self, product_id: int):
        del self.products[product_id]
        self.observations = {key: row for key, row in self.observations.items() if row.product_id != product_id}
        self.shopping.pop(product_id, None)

    def validate(self, today: date):
        for name, entries in (("next_product_id", self.products), ("next_observation_id", self.observations)):
            counter = getattr(self, name)
            validate_integer(counter, name)
            if counter <= max(entries, default=0):
                raise ValueError(f"{name} must exceed every existing ID")
        names = set()
        for key, product in self.products.items():
            if type(key) is not int or key != product.id:
                raise ValueError("product id does not match its key")
            if product.name.casefold() in names:
                raise ValueError(f"duplicate product name {product.name!r}")
            names.add(product.name.casefold())
        for key, row in self.observations.items():
            if type(key) is not int or key != row.id:
                raise ValueError("observation id does not match its key")
            if row.date > today:
                raise ValueError(f"observation {row.id} date cannot be in the future")
            self._referenced(row.product_id).require_unit(row.unit)
        for key, item in self.shopping.items():
            if type(key) is not int or key != item.product_id:
                raise ValueError("shopping item product id does not match its key")
            product = self._referenced(item.product_id)
            if item.unit != "packs":
                product.require_unit(item.unit)

    def _referenced(self, product_id: int) -> Product:
        if product_id not in self.products:
            raise ValueError(f"unknown product id {product_id}")
        return self.products[product_id]

    def snapshot(self) -> dict:
        data = {"version": VERSION, **{name: getattr(self, name) for name in COUNTERS}}
        for section in SECTIONS.values():
            entries = getattr(self, section)
            data[section] = [record(entries[key]) for key in sorted(entries)]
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
    if kind == "observation":
        row = {**row, "date": parse_date(row["date"])}
    item = MODELS[kind](**row)
    key = item.product_id if kind == "item" else item.id
    entries = getattr(database, SECTIONS[kind])
    if key in entries:
        raise ValueError(f"duplicate {kind} key {key}")
    entries[key] = item


def _decode(data, today: date) -> Database:
    if not isinstance(data, dict) or data.keys() != {"version", *COUNTERS, *SECTIONS.values()}:
        raise ValueError("expected version, both ID counters, products, observations and shopping")
    if type(data["version"]) is not int or data["version"] != VERSION:
        raise ValueError(f"unsupported version; expected {VERSION}")
    database = Database(**{name: data[name] for name in COUNTERS})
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
        json.dump(database.snapshot(), handle, ensure_ascii=False, allow_nan=False, indent=2)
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
                for name in ("archived", "promo"):
                    if name in row:
                        row[name] = str(row[name]).lower()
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
        if name in ("archived", "promo"):
            if value not in ("true", "false"):
                raise ValueError(f"{name} must be true or false")
            value = value == "true"
        elif name == "target_cents" and not value:
            value = None
        elif name in ("id", "pack") or name.endswith(("_id", "_cents")):
            try:
                value = positive_int(value)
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
    incoming.next_product_id = counters["next_product_id"]
    incoming.next_observation_id = counters["next_observation_id"]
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
    for name in COUNTERS:
        setattr(incoming, name, max(getattr(database, name), getattr(incoming, name)))
    incoming.validate(today)
    return incoming
