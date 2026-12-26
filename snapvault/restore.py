"""Preflight destination paths and stage verified data before replacing files."""

import os
import stat
import tempfile
from pathlib import Path

from .repository import check_object


def check_destination(destination, entries, force):
    for parent in [*reversed(destination.parents), destination]:
        if parent.is_symlink():
            raise ValueError(f"refusing destination symlink: {parent}")
    if destination.exists():
        if not destination.is_dir():
            raise ValueError(f"not a directory: {destination}")
        if not force and any(destination.iterdir()):
            raise ValueError(f"destination is not empty (use --force): {destination}")
    for entry in entries:
        path = destination / entry["path"]
        try:
            mode = path.lstat().st_mode
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(mode):
            raise ValueError(f"refusing destination symlink: {path}")
        expected = stat.S_ISDIR if entry["type"] == "dir" else stat.S_ISREG
        if not expected(mode):
            raise ValueError(f"destination type conflict: {path}")


def set_mtime(path, entry):
    os.utime(path, ns=(entry["mtime"], entry["mtime"]), follow_symlinks=False)


def restore(repo, snapshot_id, destination, force=False):
    if snapshot_id == "latest":
        ids = repo.ids()
        if not ids:
            raise ValueError("no snapshots")
        snapshot_id = ids[-1]
    snapshot = repo.load(snapshot_id)
    entries = sorted(snapshot["entries"], key=lambda entry: entry["path"])
    check_destination(destination, entries, force)
    repo.check_separate(destination)
    destination.mkdir(parents=True, exist_ok=True)
    directories = [entry for entry in entries if entry["type"] == "dir"]
    files = [entry for entry in entries if entry["type"] == "file"]
    with tempfile.TemporaryDirectory(dir=destination, prefix=".snapvault-") as staging:
        for index, entry in enumerate(files):
            temporary = Path(staging) / str(index)
            with temporary.open("xb") as output:
                check_object(repo.objects / entry["hash"], entry["size"], output)
            set_mtime(temporary, entry)
        for entry in directories:
            (destination / entry["path"]).mkdir(exist_ok=True)
        for index, entry in enumerate(files):
            (Path(staging) / str(index)).replace(destination / entry["path"])
        for entry in reversed(directories):
            set_mtime(destination / entry["path"], entry)
    return snapshot_id, len(files), len(directories)
