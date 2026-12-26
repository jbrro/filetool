"""Repository layout, atomic publication and manifest validation."""

import hashlib
import json
import re
import stat
import tempfile
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path


FORMAT = "snapvault 1\n"
TIME_FORMAT = "%Y%m%dT%H%M%S%fZ"
SNAPSHOT_ID = re.compile(r"[0-9]{8}T[0-9]{12}Z-[0-9a-f]{12}")
DIGEST = re.compile(r"[0-9a-f]{64}")


@contextmanager
def atomic_file(path):
    output = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    temporary = Path(output.name)
    try:
        with output:
            yield output
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def hash_stream(source, output=None):
    digest = hashlib.sha256()
    while block := source.read(1024 * 1024):
        digest.update(block)
        if output is not None:
            output.write(block)
    return digest.hexdigest()


def check_object(path, size=None, output=None):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"not a regular object: {path.name}")
    with path.open("rb") as source:
        if hash_stream(source, output) != path.name:
            raise ValueError(f"object hash mismatch: {path.name}")
    if size is not None and info.st_size != size:
        raise ValueError(f"object size mismatch: {path.name}")


def check_relative(path):
    if (not isinstance(path, str) or any(char in path for char in "\x00\\:")
            or any(part in ("", ".", "..") for part in path.split("/"))):
        raise ValueError(f"unsafe snapshot path: {path!r}")


def validate_entries(entries):
    if not isinstance(entries, list):
        raise ValueError("invalid entries")
    paths = {}
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("invalid entry")
        path = entry.get("path")
        check_relative(path)
        kind = entry.get("type")
        if path in paths or kind not in ("file", "dir") or type(entry.get("mtime")) is not int:
            raise ValueError(f"duplicate or invalid entry: {path!r}")
        paths[path] = kind
        if kind == "file":
            digest = entry.get("hash")
            if not isinstance(digest, str) or not DIGEST.fullmatch(digest):
                raise ValueError(f"invalid object hash: {path!r}")
            if type(entry.get("size")) is not int or entry["size"] < 0:
                raise ValueError(f"invalid file size: {path!r}")
    for path in paths:
        parent = path.rpartition("/")[0]
        if parent and paths.get(parent) != "dir":
            raise ValueError(f"invalid parent directory: {parent!r}")


def fingerprint(entries):
    data = json.dumps(entries, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(data).hexdigest()[:12]


class Repository:
    def __init__(self, root):
        self.root = root
        self.marker = root / ".snapvault"
        self.objects = root / "objects"
        self.snapshots = root / "snapshots"

    def initialize(self):
        if self.root.is_symlink():
            raise ValueError("repository cannot be a symlink")
        self.root.mkdir(parents=True, exist_ok=True)
        if any(self.root.iterdir()):
            self.check()
            return
        self.objects.mkdir()
        self.snapshots.mkdir()
        self.marker.write_text(FORMAT, encoding="ascii")

    def check(self):
        if (any(path.is_symlink() or not path.is_dir()
                for path in (self.root, self.objects, self.snapshots))
                or self.marker.is_symlink() or not self.marker.is_file()
                or self.marker.read_text(encoding="ascii") != FORMAT):
            raise ValueError(f"not a snapvault repository: {self.root}")

    def check_separate(self, directory):
        root = self.root.resolve()
        other = directory.resolve()
        if root.is_relative_to(other) or other.is_relative_to(root):
            raise ValueError(f"directory overlaps repository: {directory}")

    @contextmanager
    def writer(self):
        lock = self.root / ".write-lock"
        try:
            lock.mkdir()
        except FileExistsError as error:
            raise ValueError(f"repository locked: {lock}") from error
        try:
            yield
        finally:
            lock.rmdir()

    def ids(self, errors=None):
        ids = []
        for path in sorted(self.snapshots.iterdir()):
            if path.suffix == ".json" and SNAPSHOT_ID.fullmatch(path.stem):
                ids.append(path.stem)
            else:
                message = f"unexpected manifest name: {path.name!r}"
                if errors is None:
                    raise ValueError(message)
                errors.append(message)
        return ids

    def load(self, snapshot_id):
        if not SNAPSHOT_ID.fullmatch(snapshot_id):
            raise ValueError(f"invalid snapshot ID: {snapshot_id!r}")
        path = self.snapshots / f"{snapshot_id}.json"
        if not stat.S_ISREG(path.lstat().st_mode):
            raise ValueError(f"not a regular manifest: {path}")
        try:
            snapshot = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(snapshot, dict) or snapshot.get("id") != snapshot_id:
                raise ValueError("invalid manifest ID")
            entries = snapshot.get("entries")
            validate_entries(entries)
            if fingerprint(entries) != snapshot_id.split("-")[1]:
                raise ValueError("manifest hash mismatch")
        except ValueError as error:
            raise ValueError(f"{path.name}: {error}") from error
        return snapshot

    def save(self, entries, stats, previous_id):
        validate_entries(entries)
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        if previous_id:
            previous = datetime.strptime(previous_id.split("-")[0], TIME_FORMAT)
            now = max(now, previous + timedelta(microseconds=1))
        snapshot_id = f"{now.strftime(TIME_FORMAT)}-{fingerprint(entries)}"
        snapshot = {"id": snapshot_id, "entries": entries, "stats": stats}
        with atomic_file(self.snapshots / f"{snapshot_id}.json") as output:
            output.write((json.dumps(snapshot, indent=2) + "\n").encode())
        return snapshot_id
