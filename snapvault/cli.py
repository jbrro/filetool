"""Command-line interface for snapvault."""

import argparse
import sys
from pathlib import Path

from .backup import backup
from .maintenance import prune, verify
from .repository import Repository
from .restore import restore


def retention(text):
    count = int(text)
    if count < 0:
        raise argparse.ArgumentTypeError("keep must be non-negative")
    return count


def build_parser():
    parser = argparse.ArgumentParser(prog="snapvault", description="Local directory snapshots")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("init", help="initialize an empty repository")
    backup = commands.add_parser("backup", help="save a new snapshot")
    backup.add_argument("source", type=Path, help="directory to back up")
    commands.add_parser("list", help="show snapshots, newest first")
    restore = commands.add_parser("restore", help="restore a snapshot to a directory")
    commands.add_parser("verify", help="check manifests and all stored objects")
    prune = commands.add_parser("prune", help="preview or apply snapshot retention and GC")
    for command in commands.choices.values():
        command.allow_abbrev = False
        command.add_argument("repo", type=Path, help="snapvault repository directory")
    restore.add_argument("snapshot", help="snapshot ID or latest")
    restore.add_argument("destination", type=Path)
    restore.add_argument("--force", action="store_true", help="allow replacing existing regular files")
    prune.add_argument("--keep", required=True, type=retention, metavar="N",
                       help="keep the newest N snapshots (0 removes all)")
    mode = prune.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="preview only (default)")
    mode.add_argument("--apply", action="store_true", help="delete snapshots and unreferenced objects")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        repo = Repository(args.repo)
        if args.command == "init":
            repo.initialize()
            print(f"initialized {repo.root}")
            return 0
        repo.check()
        if args.command == "backup":
            snapshot_id, stats = backup(repo, args.source)
            print(f"snapshot {snapshot_id}")
            print(" ".join(f"{key}={value}" for key, value in stats.items()))
        elif args.command == "list":
            for snapshot_id in reversed(repo.ids()):
                snapshot = repo.load(snapshot_id)
                files = [entry for entry in snapshot["entries"] if entry["type"] == "file"]
                size = sum(entry["size"] for entry in files)
                print(f"{snapshot_id} files={len(files)} bytes={size}")
        elif args.command == "restore":
            snapshot_id, files, dirs = restore(repo, args.snapshot, args.destination, args.force)
            print(f"restored {snapshot_id} files={files} dirs={dirs}")
        elif args.command == "verify":
            snapshots, objects, errors = verify(repo)
            for error in errors:
                print(f"snapvault: {error}", file=sys.stderr)
            print(f"snapshots={snapshots} objects={objects} errors={len(errors)}")
            return 1 if errors else 0
        elif args.command == "prune":
            removed, garbage, size = prune(repo, args.keep, args.apply)
            mode = "applied" if args.apply else "dry-run"
            print(f"{mode} delete_snapshots={len(removed)} delete_objects={len(garbage)} bytes={size}")
            for snapshot_id in removed:
                print(f"snapshot {snapshot_id}")
            for path in garbage:
                print(f"object {path.name}")
        return 0
    except (OSError, ValueError, OverflowError, RecursionError) as error:
        print(f"snapvault: {error}", file=sys.stderr)
        return 1
