"""Scan a vault and persist its parsed notes."""

import hashlib
import json
import os
import tempfile
from pathlib import Path

from .parser import parse_note

INDEX_NAME = ".notevault.json"
VERSION = 1


def index_path(root):
    root = Path(root)
    if root.is_symlink() or not root.is_dir():
        raise ValueError(f"expected a notes directory (not a symlink): {root}")
    path = root / INDEX_NAME
    if path.is_symlink():
        raise ValueError(f"index must not be a symlink: {path}")
    return path


def valid_note(note):
    if not isinstance(note, dict):
        return False
    for field in ("title", "body", "sha256"):
        if not isinstance(note.get(field), str):
            return False
    for field in ("tags", "links"):
        values = note.get(field)
        if not isinstance(values, list) or not all(isinstance(value, str) for value in values):
            return False
    tasks = note.get("todos")
    return (
        isinstance(note.get("stamp"), dict)
        and isinstance(note.get("words"), int)
        and isinstance(note.get("headings"), list)
        and isinstance(tasks, list)
        and all(isinstance(task, dict) and isinstance(task.get("text"), str)
                and isinstance(task.get("line"), int) and isinstance(task.get("done"), bool)
                and "due" in task and isinstance(task["due"], (str, type(None))) for task in tasks)
    )


def load_index(root):
    path = index_path(root)
    if not path.exists():
        raise FileNotFoundError(f"no index in {root}; run 'notevault index' first")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as error:
        raise ValueError(f"invalid JSON index: {path}") from error
    if isinstance(data, dict) and data.get("version") == VERSION:
        notes = data.get("notes")
        if isinstance(notes, dict) and all(valid_note(note) for note in notes.values()):
            return notes
    raise ValueError(f"invalid or unsupported index: {path}")


def save_index(path, notes):
    stream = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=".notevault-", delete=False)
    temporary = Path(stream.name)
    try:
        with stream:
            json.dump({"version": VERSION, "notes": notes}, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def scan_markdown(root):
    root = index_path(root).parent

    def fail(error):
        raise error

    for directory, folders, files in os.walk(root, onerror=fail):
        parent = Path(directory)
        folders[:] = sorted(name for name in folders if not name.startswith("."))
        for name in sorted(files):
            path = parent / name
            if not name.startswith(".") and path.suffix.casefold() == ".md":
                if not path.is_symlink() and path.is_file():
                    yield path


def build_index(root):
    destination = index_path(root)
    previous = load_index(root) if destination.exists() else {}
    notes = {}
    counts = {"added": 0, "updated": 0, "skipped": 0}
    for path in scan_markdown(root):
        name = path.relative_to(destination.parent).as_posix()
        old = previous.get(name)
        info = path.stat()
        stamp = {"mtime_ns": info.st_mtime_ns, "ctime_ns": info.st_ctime_ns, "size": info.st_size}
        if old and old["stamp"] == stamp:
            notes[name] = old
            counts["skipped"] += 1
            continue

        data = path.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if old and old["sha256"] == digest:
            note = old.copy()
            counts["skipped"] += 1
        else:
            try:
                text = data.decode("utf-8-sig")
            except UnicodeDecodeError as error:
                raise ValueError(f"not a UTF-8 note: {name}") from error
            note = parse_note(text, name)
            counts["updated" if old else "added"] += 1
        note.update(stamp=stamp, sha256=digest)
        notes[name] = note

    if not destination.exists() or previous != notes:
        save_index(destination, notes)
    counts["removed"] = len(previous.keys() - notes.keys())
    return {"notes": len(notes), **counts}
