"""Versioned JSON snapshots and lossless CSV interchange."""

from __future__ import annotations

import csv
import json
import os
import sys
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass, field, fields, replace
from datetime import date, timedelta
from pathlib import Path

from .models import Card, Review, nonnegative_int, parse_date, positive_int
from .srs import schedule


VERSION = 1
CARD_FIELDS = tuple(item.name for item in fields(Card))
REVIEW_FIELDS = tuple(item.name for item in fields(Review) if item.name != "card_id")
CSV_FIELDS = ("type", *CARD_FIELDS, *REVIEW_FIELDS)


@dataclass
class Database:
    cards: dict[int, Card] = field(default_factory=dict)
    history: list[Review] = field(default_factory=list)
    next_id: int = 1

    def get(self, card_id: int) -> Card:
        if card_id not in self.cards:
            raise ValueError(f"no card with id {card_id}")
        return self.cards[card_id]

    def ordered(self) -> list[Card]:
        return [self.cards[key] for key in sorted(self.cards)]

    def insert(self, card: Card):
        if card.id in self.cards:
            raise ValueError(f"duplicate card id {card.id}")
        self.cards[card.id] = card
        self.next_id = max(self.next_id, card.id + 1)

    def delete(self, card_id: int):
        del self.cards[card_id]
        self.history = [review for review in self.history if review.card_id != card_id]

    def review(self, card_id: int, grade: int, today: date) -> Review:
        card = self.get(card_id)
        if card.last_grade is not None and today < card.due - timedelta(days=card.interval):
            raise ValueError(f"cannot review card {card_id} before its last review")
        updated = schedule(card, grade, today)
        entry = Review(today, card_id, grade, card.interval, updated.interval)
        self.cards[card_id] = updated
        self.history.append(entry)
        return entry

    def validate(self):
        if type(self.next_id) is not int or self.next_id <= max(self.cards, default=0):
            raise ValueError("next_id must be a positive integer greater than all card IDs")
        replay = Database()
        for key, card in self.cards.items():
            if type(key) is not int or key != card.id:
                raise ValueError("card id does not match its key")
            replay.insert(Card(key, card.deck, card.front, card.back, card.created, card.due, card.tags))
        for entry in self.history:
            if replay.review(entry.card_id, entry.grade, entry.date) != entry:
                raise ValueError(f"inconsistent review intervals for card {entry.card_id}")
        for key, card in self.cards.items():
            if replay.cards[key] != replace(card, suspended=False):
                raise ValueError(f"schedule does not match review history for card {key}")


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _card(record) -> Card:
    if not isinstance(record, dict) or record.keys() != set(CARD_FIELDS):
        raise ValueError("expected a card object with all card fields")
    if not isinstance(record["tags"], list):
        raise ValueError("tags must be an array")
    return Card(**dict(record, created=parse_date(record["created"]), due=parse_date(record["due"]),
                       tags=tuple(record["tags"])))


def _decode(data) -> Database:
    if not isinstance(data, dict) or data.keys() != {"version", "next_id", "cards", "history"}:
        raise ValueError("expected version, next_id, cards and history")
    if type(data["version"]) is not int or data["version"] != VERSION:
        raise ValueError(f"unsupported version; expected {VERSION}")
    if not isinstance(data["cards"], list) or not isinstance(data["history"], list):
        raise ValueError("cards and history must be arrays")
    database = Database()
    for record in data["cards"]:
        database.insert(_card(record))
    for record in data["history"]:
        if not isinstance(record, dict) or record.keys() != {"card_id", *REVIEW_FIELDS}:
            raise ValueError("expected a review object with all review fields")
        database.history.append(Review(**dict(record, date=parse_date(record["date"]))))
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
    data = {
        "version": VERSION, "next_id": database.next_id,
        "cards": [card.record() for card in database.ordered()],
        "history": [entry.record() for entry in database.history],
    }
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
        for card in database.ordered():
            row = card.record()
            row["tags"] = json.dumps(card.tags, ensure_ascii=False, separators=(",", ":"))
            row["suspended"] = str(card.suspended).lower()
            writer.writerow({"type": "card", **row})
        for entry in database.history:
            row = entry.record()
            writer.writerow({"type": "review", "id": row.pop("card_id"), **row})
        if database.next_id > max(database.cards, default=0) + 1:
            writer.writerow({"type": "next_id", "id": database.next_id})


def _csv_card(row: dict, card_id: int) -> Card:
    if row["suspended"] not in ("true", "false"):
        raise ValueError("suspended must be true or false")
    return _card({
        "id": card_id, "deck": row["deck"], "front": row["front"], "back": row["back"],
        "created": row["created"], "due": row["due"], "tags": json.loads(row["tags"]),
        "interval": nonnegative_int(row["interval"]), "ease": float(row["ease"]),
        "repetitions": nonnegative_int(row["repetitions"]), "lapses": nonnegative_int(row["lapses"]),
        "last_grade": nonnegative_int(row["last_grade"]) if row["last_grade"] else None,
        "suspended": row["suspended"] == "true",
    })


def _read_csv(reader) -> Database:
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
        card_id = positive_int(row.pop("id"))
        if kind == "card":
            if any(row[key] for key in REVIEW_FIELDS):
                raise ValueError("unexpected review fields on card row")
            incoming.insert(_csv_card(row, card_id))
        elif kind == "review":
            if any(row[key] for key in CARD_FIELDS[1:]) or card_id not in incoming.cards:
                raise ValueError("expected review fields only and a preceding card row for this id")
            incoming.history.append(Review(parse_date(row["date"]), card_id, nonnegative_int(row["grade"]),
                                           nonnegative_int(row["interval_before"]), positive_int(row["interval_after"])))
        elif kind == "next_id":
            if counter is not None or any(row.values()):
                raise ValueError("expected one next_id row with only an id")
            counter = card_id
        else:
            raise ValueError(f"unknown CSV row type {kind!r}")
    if counter is not None:
        incoming.next_id = counter
    incoming.validate()
    return incoming


def import_csv(path: Path, database: Database) -> Database:
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle, strict=True)
        previous_limit = csv.field_size_limit(sys.maxsize)
        try:
            incoming = _read_csv(reader)
        except (ValueError, csv.Error, RecursionError) as error:
            raise ValueError(f"CSV line {reader.line_num}: {error}") from error
        finally:
            csv.field_size_limit(previous_limit)
    merged = Database(database.cards.copy(), database.history + incoming.history, database.next_id)
    for card in incoming.cards.values():
        merged.insert(card)
    merged.next_id = max(merged.next_id, incoming.next_id)
    return merged
