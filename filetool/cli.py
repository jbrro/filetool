"""Command-line interface for filetool."""

import argparse
import sys
import time
from pathlib import Path

from .dedupe import find_duplicates
from .files import Move, is_link, select_files
from .history import apply_moves, plan_undo
from .rename import Rules, plan_renames


def build_parser(undo=False):
    parser = argparse.ArgumentParser(
        prog="python -m filetool undo" if undo else "python -m filetool",
        description=("Restore files from an apply log." if undo else
                     "Batch rename files or quarantine duplicates. Preview by default."),
        epilog=None if undo else "Undo: python -m filetool undo DIRECTORY [--id ID] [--apply]",
        allow_abbrev=False,
    )
    parser.add_argument("directory", type=Path, help="directory to work inside")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="perform the changes")
    mode.add_argument("--dry-run", action="store_true", help="preview only (default)")
    if undo:
        parser.add_argument("--id", help="numeric log ID (default: latest outstanding operation)")
        return parser
    parser.add_argument("-r", "--recursive", action="store_true", help="include subdirectories")
    parser.add_argument("--hidden", action="store_true", help="include dotfiles and hidden directories")
    parser.add_argument("--ext", action="append", default=[], help="extension to include (repeatable)")
    rename = parser.add_argument_group("rename (preserves the last extension)")
    rename.add_argument("--prefix", default="", help="prepend text")
    rename.add_argument("--suffix", default="", help="append text to the stem")
    rename.add_argument("--replace", nargs=2, metavar=("REGEX", "TEXT"), help="replace in the stem")
    case = rename.add_mutually_exclusive_group()
    case.add_argument("--lower", dest="case", action="store_const", const="lower", help="lowercase stems")
    case.add_argument("--upper", dest="case", action="store_const", const="upper", help="uppercase stems")
    rename.add_argument("--number", action="store_true", help="append a sequence like _001")
    rename.add_argument("--start", type=int, help="first sequence number (default: 1)")
    rename.add_argument("--pad", type=int, help="minimum digits (default: 3)")
    dedupe = parser.add_argument_group("duplicates")
    dedupe.add_argument("--dedupe", action="store_true", help="find duplicates and quarantine extras on apply")
    dedupe.add_argument("--keep", choices=("shortest", "oldest", "newest"), help="keeper (default: shortest)")
    return parser


def report_duplicates(root, paths, strategy, run_id):
    groups = find_duplicates(root, paths, strategy)
    quarantine = root / ".filetool" / "quarantine" / run_id
    moves = []
    for index, group in enumerate(groups, 1):
        print(f"Group {index} ({group.size} bytes each)")
        print(f"  KEEP   {group.keep.relative_to(root)}")
        for path in group.remove:
            relative = path.relative_to(root)
            target = quarantine / relative
            print(f"  REMOVE {relative} -> {target.relative_to(root)}")
            moves.append(Move(path, target))
    print(f"Duplicate groups: {len(groups)}; to quarantine: {len(moves)}")
    return moves


def report_renames(root, paths, args):
    rules = Rules(
        prefix=args.prefix, suffix=args.suffix, case=args.case,
        replace=tuple(args.replace) if args.replace else None,
        number=args.number, start=1 if args.start is None else args.start,
        pad=3 if args.pad is None else args.pad,
    )
    moves, skipped = plan_renames(paths, rules)
    for move in skipped:
        print(f"SKIP (collision): {move.source.relative_to(root)} -> {move.target.relative_to(root)}")
    for move in moves:
        print(f"{move.source.relative_to(root)} -> {move.target.relative_to(root)}")
    print(f"Renames: {len(moves)}; skipped: {len(skipped)}")
    return moves


def run(args, undo):
    if is_link(args.directory):
        raise ValueError("the root directory must not be a link")
    root = args.directory.resolve(strict=True)
    if not root.is_dir():
        raise ValueError(f"not a directory: {root}")
    run_id = str(time.time_ns())
    print("APPLY" if args.apply else "DRY RUN")
    if undo:
        undo_of, moves = plan_undo(root, args.id)
        print(f"Undo {undo_of}: {len(moves)} to restore")
        for move in moves:
            print(f"RESTORE {move.source.relative_to(root)} -> {move.target.relative_to(root)}")
        if args.apply:
            apply_moves(root, run_id, "undo", moves, undo_of)
        return

    paths = select_files(root, args.recursive, args.ext, args.hidden)
    if args.dedupe:
        moves = report_duplicates(root, paths, args.keep or "shortest", run_id)
    else:
        moves = report_renames(root, paths, args)
    if args.apply:
        apply_moves(root, run_id, "dedupe" if args.dedupe else "rename", moves)


def validate_options(parser, args):
    renaming = any((args.prefix, args.suffix, args.replace, args.case, args.number))
    if renaming == args.dedupe:
        parser.error("choose either rename rules or --dedupe")
    if args.keep and not args.dedupe:
        parser.error("--keep requires --dedupe")
    if not args.number and (args.start is not None or args.pad is not None):
        parser.error("--start and --pad require --number")


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    undo = bool(argv and argv[0] == "undo")
    parser = build_parser(undo)
    args = parser.parse_args(argv[1:] if undo else argv)
    if not undo:
        validate_options(parser, args)
    try:
        run(args, undo)
    except (ValueError, OSError) as error:
        print(f"filetool: {error}", file=sys.stderr)
        return 1
    return 0
