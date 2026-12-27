"""Versioned JSON snapshots and one-row-per-session CSV interchange."""

from __future__ import annotations

import csv
import json
import os
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from .models import (
    Session, WorkSet, decimal_text, exercise_name, parse_date, parse_decimal,
    parse_rpe, parse_sets, positive_int,
)


VERSION = 1
CSV_FIELDS = ("id", "date", "exercise", "sets", "unit", "rpe", "note")


@dataclass
class Database:
    sessions: dict[int, Session] = field(default_factory=dict)
    next_id: int = 1

    def insert(self, session: Session):
        if type(session.id) is not int or session.id < 1:
            raise ValueError("session id must be a positive integer")
        if session.id in self.sessions:
            raise ValueError(f"duplicate session id {session.id}")
        self.sessions[session.id] = session
        self.next_id = max(self.next_id, session.id + 1)


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _load_session(record: dict) -> Session:
    if not isinstance(record, dict) or not isinstance(record.get("note"), str):
        raise ValueError("expected a session object with a text note")
    sets = record.get("sets")
    if not isinstance(sets, list) or not sets or not all(isinstance(item, dict) for item in sets):
        raise ValueError("sets must be a non-empty array of objects")
    session = Session(
        record["id"], parse_date(record["date"]), exercise_name(record["exercise"]),
        tuple(WorkSet(item["reps"], parse_decimal(item["kg"], "kg")) for item in sets),
        record["note"], parse_rpe(record["rpe"]) if record["rpe"] is not None else None,
    )
    if session.record() != record:
        raise ValueError("unexpected fields or noncanonical session data")
    session.note.encode("utf-8")
    return session


def _decode(data: dict) -> Database:
    if not isinstance(data, dict) or data.keys() != {"version", "next_id", "sessions"}:
        raise ValueError("expected version, next_id and sessions")
    if type(data["version"]) is not int or data["version"] != VERSION:
        raise ValueError(f"unsupported version; expected {VERSION}")
    if not isinstance(data["sessions"], list):
        raise ValueError("sessions must be an array")
    database = Database()
    for index, record in enumerate(data["sessions"], 1):
        try:
            database.insert(_load_session(record))
        except KeyError as error:
            raise ValueError(f"session {index}: missing field {error}") from error
        except ValueError as error:
            raise ValueError(f"session {index}: {error}") from error
    if type(data["next_id"]) is not int or data["next_id"] < database.next_id:
        raise ValueError("next_id must be a positive integer greater than all session IDs")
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
        "sessions": [session.record() for session in database.sessions.values()],
    }
    with _atomic_writer(path) as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def check_destination(path: Path, force: bool):
    if path.is_symlink():
        raise ValueError(f"refusing to replace a symlink: {path}")
    if path.exists() and not force:
        raise ValueError(f"refusing to overwrite {path}; use --force")


def export_csv(path: Path, database: Database, db_path: Path, force: bool):
    if path.resolve() == db_path.resolve() or (path.exists() and db_path.exists() and path.samefile(db_path)):
        raise ValueError("cannot export over the database")
    check_destination(path, force)
    with _atomic_writer(path) as handle:
        writer = csv.writer(handle)
        writer.writerow(CSV_FIELDS)
        for session in database.sessions.values():
            sets = ",".join(f"{work.reps}x{decimal_text(work.kg)}" for work in session.sets)
            writer.writerow((session.id, session.date, session.exercise, sets, "kg", session.rpe_text, session.note))


def import_csv(path: Path, database: Database) -> Database:
    merged = Database(database.sessions.copy(), database.next_id)
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle, strict=True)
        header = next(reader, [])
        if (not {"date", "exercise", "sets"}.issubset(header) or len(header) != len(set(header))
                or not set(header).issubset(CSV_FIELDS)):
            raise ValueError(f"invalid CSV header; need date, exercise, sets; allowed: {', '.join(CSV_FIELDS)}")
        for fields in reader:
            if len(fields) != len(header):
                raise ValueError(f"CSV line {reader.line_num}: expected {len(header)} columns")
            row = dict(zip(header, fields))
            try:
                merged.insert(Session(
                    positive_int(row["id"]) if row.get("id") else merged.next_id,
                    parse_date(row["date"]), exercise_name(row["exercise"]),
                    parse_sets(row["sets"], row.get("unit") or "kg"), row.get("note", ""),
                    parse_rpe(row["rpe"]) if row.get("rpe") else None,
                ))
            except ValueError as error:
                raise ValueError(f"CSV line {reader.line_num}: {error}") from error
    return merged
