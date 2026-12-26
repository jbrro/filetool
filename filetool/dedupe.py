"""Group duplicate files and select a deterministic keeper."""

import hashlib
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from .files import check_directory, file_identity, no_follow


@dataclass(frozen=True)
class DuplicateGroup:
    size: int
    keep: Path
    remove: tuple[Path, ...]


def file_hash(path):
    digest = hashlib.sha256()
    with open(path, "rb", opener=no_follow) as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.digest()


def find_duplicates(root, paths, strategy):
    by_size = defaultdict(list)
    identities = {}
    for path in paths:
        identities[path] = file_identity(root, path)
        by_size[identities[path]["size"]].append(path)

    def priority(path):
        if strategy == "oldest":
            return identities[path]["mtime_ns"], path.as_posix()
        if strategy == "newest":
            return -identities[path]["mtime_ns"], path.as_posix()
        return len(path.as_posix()), path.as_posix()

    groups = []
    for size, candidates in by_size.items():
        if len(candidates) < 2:
            continue
        by_hash = defaultdict(list)
        for path in candidates:
            check_directory(root, path.parent)
            by_hash[file_hash(path)].append(path)
        for matches in by_hash.values():
            if len(matches) > 1:
                keep = min(matches, key=priority)
                groups.append(DuplicateGroup(size, keep, tuple(path for path in matches if path != keep)))
    for group in groups:
        for path in (group.keep, *group.remove):
            if file_identity(root, path) != identities[path]:
                raise ValueError(f"file changed during duplicate scan: {path}")
    return groups
