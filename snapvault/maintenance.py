"""Repository integrity checks and snapshot retention."""

import stat
from contextlib import nullcontext

from .repository import DIGEST, check_object


def verify(repo):
    errors = []
    references = {}
    ids = repo.ids(errors)
    for snapshot_id in ids:
        try:
            for entry in repo.load(snapshot_id)["entries"]:
                if entry["type"] == "file":
                    digest = entry["hash"]
                    if references.setdefault(digest, entry["size"]) != entry["size"]:
                        errors.append(f"{snapshot_id}: conflicting object size: {digest}")
        except (OSError, ValueError, RecursionError) as error:
            errors.append(str(error))
    checked = 0
    for path in sorted(repo.objects.iterdir()):
        if not DIGEST.fullmatch(path.name):
            errors.append(f"unexpected object name: {path.name!r}")
            continue
        checked += 1
        try:
            check_object(path, references.pop(path.name, None))
        except (OSError, ValueError) as error:
            errors.append(str(error))
    errors.extend(f"missing object: {digest}" for digest in sorted(references))
    return len(ids), checked, errors


def prune(repo, keep, apply=False):
    with repo.writer() if apply else nullcontext():
        ids = repo.ids()
        cutoff = max(0, len(ids) - keep)
        removed = ids[:cutoff]
        live = set()
        for index, snapshot_id in enumerate(ids):
            entries = repo.load(snapshot_id)["entries"]
            if index >= cutoff:
                live.update(entry["hash"] for entry in entries if entry["type"] == "file")

        garbage = []
        size = 0
        for path in sorted(repo.objects.iterdir()):
            info = path.lstat()
            if not DIGEST.fullmatch(path.name) or not stat.S_ISREG(info.st_mode):
                raise ValueError(f"unexpected object: {path}")
            if path.name in live:
                live.remove(path.name)
            else:
                garbage.append(path)
                size += info.st_size
        if live:
            raise ValueError(f"missing object in retained snapshots: {min(live)}")
        if apply:
            for snapshot_id in removed:
                (repo.snapshots / f"{snapshot_id}.json").unlink()
            for path in garbage:
                path.unlink()
        return removed, garbage, size
