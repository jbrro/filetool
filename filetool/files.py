"""Shared file selection and move operations."""

import os
import stat
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Move:
    source: Path
    target: Path


def is_link(path):
    return path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction())


def check_directory(root, directory, *, create=False):
    parts = directory.relative_to(root).parts
    if ".." in parts:
        raise ValueError(f"unsafe directory: {directory}")
    current = root
    for part in parts:
        current = current / part
        if is_link(current):
            raise ValueError(f"unsafe directory: {current}")
        if create:
            current.mkdir(mode=0o700, exist_ok=True)
        if not stat.S_ISDIR(current.lstat().st_mode):
            raise ValueError(f"not a directory: {current}")


def file_identity(root, path):
    check_directory(root, path.parent)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f"not a regular file: {path}")
    return {"device": info.st_dev, "inode": info.st_ino, "size": info.st_size, "mtime_ns": info.st_mtime_ns}


def no_follow(path, flags):
    return os.open(path, flags | getattr(os, "O_NOFOLLOW", 0))


def move_file(root, move, expected):
    check_directory(root, move.target.parent)
    if file_identity(root, move.source) != expected:
        raise ValueError(f"file changed: {move.source}")
    os.link(move.source, move.target, follow_symlinks=False)
    move.source.unlink()


def select_files(root, recursive=False, extensions=(), hidden=False):
    allowed = {extension.lstrip(".").casefold() for extension in extensions}
    selected = []
    pending = [root]
    while pending:
        directory = pending.pop()
        check_directory(root, directory)
        with os.scandir(directory) as entries:
            for entry in entries:
                if entry.name.casefold() == ".filetool" or (not hidden and entry.name.startswith(".")):
                    continue
                path = directory / entry.name
                if recursive and entry.is_dir(follow_symlinks=False):
                    if not is_link(path):
                        pending.append(path)
                elif entry.is_file(follow_symlinks=False):
                    if not allowed or path.suffix[1:].casefold() in allowed:
                        selected.append(path)
    return sorted(selected, key=lambda path: path.relative_to(root).as_posix())
