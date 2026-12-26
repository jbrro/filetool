"""Write-ahead logs and safe reversal of file moves."""

import json
import os
from pathlib import Path

from .files import Move, check_directory, file_identity, move_file, no_follow


def apply_moves(root, run_id, operation, moves, undo_of=None):
    records = []
    for move in moves:
        check_directory(root, move.target.parent, create=operation == "dedupe")
        if os.path.lexists(move.target):
            raise ValueError(f"destination already exists: {move.target}")
        records.append({
            "source": move.source.relative_to(root).as_posix(),
            "target": move.target.relative_to(root).as_posix(),
            "identity": file_identity(root, move.source),
        })

    logs = root / ".filetool" / "logs"
    check_directory(root, logs, create=True)
    log = logs / f"{run_id}.json"
    data = {"version": 1, "operation": operation, "undo_of": undo_of, "moves": records}
    with log.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, indent=2)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    print(f"Log: {log.relative_to(root)}")
    for move, record in zip(moves, records):
        move_file(root, move, record["identity"])
    if undo_of is not None:
        (logs / f"{undo_of}.undone").touch(exist_ok=False)


def find_log(root, requested_id):
    logs = root / ".filetool" / "logs"
    if requested_id is not None and not (requested_id.isascii() and requested_id.isdecimal()):
        raise ValueError("--id must be a numeric log ID")
    try:
        check_directory(root, logs)
    except FileNotFoundError:
        raise ValueError("no logs to undo") from None
    candidates = [
        path for path in logs.iterdir()
        if path.suffix == ".json" and path.stem.isascii() and path.stem.isdecimal()
    ]
    for path in sorted(candidates, key=lambda item: int(item.stem), reverse=True):
        if requested_id is not None and path.stem != requested_id:
            continue
        if os.path.lexists(path.with_suffix(".undone")):
            continue
        file_identity(root, path)
        with open(path, encoding="utf-8", opener=no_follow) as stream:
            data = json.load(stream)
        if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("moves"), list):
            raise ValueError(f"invalid log: {path}")
        if data.get("operation") == "undo" or not data["moves"]:
            continue
        if data.get("operation") not in ("rename", "dedupe"):
            raise ValueError(f"unknown operation in {path}")
        return path.stem, data
    raise ValueError("no matching operation to undo")


def logged_path(root, value):
    if not isinstance(value, str) or not value or "\0" in value:
        raise ValueError("invalid path in log")
    path = Path(value)
    if path.anchor or not path.parts or ".." in path.parts or path.as_posix() != value:
        raise ValueError(f"unsafe path in log: {value!r}")
    return root / path


def plan_undo(root, requested_id=None):
    run_id, data = find_log(root, requested_id)
    moves = []
    seen = set()
    for record in reversed(data["moves"]):
        if not isinstance(record, dict):
            raise ValueError("invalid move in log")
        original = logged_path(root, record.get("source"))
        current = logged_path(root, record.get("target"))
        relative = original.relative_to(root)
        if any(part.casefold() == ".filetool" for part in relative.parts):
            raise ValueError("original path points into reserved storage")
        if data["operation"] == "dedupe":
            if current != root / ".filetool" / "quarantine" / run_id / relative:
                raise ValueError("invalid quarantine path in log")
        elif current.parent != original.parent or current.name.casefold() == ".filetool":
            raise ValueError("invalid rename path in log")
        if original == current or original in seen or current in seen:
            raise ValueError("overlapping moves in log")
        seen.update((original, current))
        check_directory(root, original.parent)
        check_directory(root, current.parent)
        expected = record.get("identity")
        if os.path.lexists(original):
            if not os.path.lexists(current) and file_identity(root, original) == expected:
                continue
            raise ValueError(f"cannot restore over existing path: {relative}")
        if file_identity(root, current) != expected:
            raise ValueError(f"file changed since apply: {current.relative_to(root)}")
        moves.append(Move(current, original))
    return run_id, moves
