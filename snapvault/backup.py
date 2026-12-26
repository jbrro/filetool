"""Directory scanning, whole-file deduplication and incremental statistics."""

import os
import stat
from fnmatch import fnmatchcase

from .repository import atomic_file, check_object, check_relative, hash_stream


def ignore_rules(root):
    config = root / ".snapignore"
    if config.is_symlink() or not config.is_file():
        return []
    lines = config.read_text(encoding="utf-8-sig").splitlines()
    return [line for raw in lines if (line := raw.strip()) and not line.startswith("#")]


def ignored(relative, is_dir, rules):
    for rule in rules:
        if rule.endswith("/") and not is_dir:
            continue
        pattern = rule.rstrip("/")
        subject = relative if "/" in pattern else relative.rpartition("/")[2]
        if fnmatchcase(subject, pattern.lstrip("/")):
            return True
    return False


def scan(root, rules, stats):
    def walk(directory):
        for path in sorted(directory.iterdir()):
            relative = path.relative_to(root).as_posix()
            info = path.lstat()
            is_dir = stat.S_ISDIR(info.st_mode)
            if ignored(relative, is_dir, rules):
                continue
            if stat.S_ISLNK(info.st_mode):
                stats["skipped_symlinks"] += 1
            elif is_dir:
                yield path, relative, info
                yield from walk(path)
            elif stat.S_ISREG(info.st_mode):
                if relative != ".snapignore":
                    yield path, relative, info
            else:
                stats["skipped_special"] += 1

    yield from walk(root)


def store_file(objects, path, info, seen):
    stored = False
    with path.open("rb") as source:
        digest = hash_stream(source)
        if digest not in seen:
            target = objects / digest
            if target.is_symlink() or target.exists():
                check_object(target, info.st_size)
            else:
                source.seek(0)
                with atomic_file(target) as output:
                    if hash_stream(source, output) != digest:
                        raise ValueError(f"file changed during backup: {path}")
                stored = True
            seen.add(digest)
        current = os.fstat(source.fileno())
        if (not os.path.samestat(info, current) or info.st_size != current.st_size
                or info.st_mtime_ns != current.st_mtime_ns or info.st_ctime_ns != current.st_ctime_ns):
            raise ValueError(f"file changed during backup: {path}")
    return digest, stored


def backup(repo, source):
    if source.is_symlink() or not source.is_dir():
        raise ValueError(f"expected a non-symlink source directory: {source}")
    repo.check_separate(source)
    rules = ignore_rules(source)
    stats = {"added": 0, "changed": 0, "deleted": 0, "unchanged": 0,
             "added_bytes": 0, "changed_bytes": 0, "deleted_bytes": 0,
             "stored_bytes": 0, "reused_bytes": 0, "skipped_symlinks": 0, "skipped_special": 0}
    with repo.writer():
        ids = repo.ids()
        previous_id = ids[-1] if ids else None
        previous = repo.load(previous_id)["entries"] if previous_id else []
        old_files = {entry["path"]: entry for entry in previous if entry["type"] == "file"}
        entries = []
        seen = set()
        for path, relative, info in scan(source, rules, stats):
            check_relative(relative)
            entry = {"path": relative, "mtime": info.st_mtime_ns}
            entries.append(entry)
            if stat.S_ISDIR(info.st_mode):
                entry["type"] = "dir"
                continue
            digest, stored = store_file(repo.objects, path, info, seen)
            entry.update(type="file", hash=digest, size=info.st_size)
            stats["stored_bytes" if stored else "reused_bytes"] += info.st_size
            old = old_files.pop(relative, None)
            if old is None:
                stats["added"] += 1
                stats["added_bytes"] += info.st_size
            elif old["hash"] != digest:
                stats["changed"] += 1
                stats["changed_bytes"] += info.st_size
            else:
                stats["unchanged"] += 1
        stats["deleted"] = len(old_files)
        stats["deleted_bytes"] = sum(entry["size"] for entry in old_files.values())
        return repo.save(entries, stats, previous_id), stats
