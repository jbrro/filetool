"""Command line entry point for the local notes index."""

import argparse
import json
import sys
from datetime import date
from pathlib import Path

from .graph import LinkGraph
from .index import build_index, load_index
from .report import open_todos, report
from .search import search


def reference_date(value):
    try:
        day = date.fromisoformat(value)
        if day.isoformat() == value:
            return day
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("expected a valid date (YYYY-MM-DD)")


def parse_args(argv):
    output = argparse.ArgumentParser(add_help=False)
    output.add_argument("--json", action="store_true", help="emit JSON instead of text")
    options, remaining = output.parse_known_args(argv)
    parser = argparse.ArgumentParser(prog="notevault", parents=[output],
                                     description="Index and query Markdown notes locally.")
    commands = parser.add_subparsers(dest="command", required=True)

    def command(name, description):
        subparser = commands.add_parser(name, parents=[output], help=description, description=description)
        subparser.add_argument("root", type=Path, help="directory containing the notes")
        return subparser

    command("index", "Build or refresh .notevault.json under ROOT.")
    find = command("search", "Rank indexed notes matching a query.")
    find.add_argument("query", nargs="+", help='words, "phrases", AND, OR, tag:NAME or title:TEXT')
    links = command("backlinks", "Show notes linking to a target, or the entire reverse graph.")
    links.add_argument("target", nargs="?", help="note title, stem or path relative to ROOT")
    summary = command("report", "Show statistics, orphan notes and broken links.")
    tasks = command("todos", "List open tasks in due date order.")
    tasks.add_argument("--overdue", action="store_true", help="only tasks due before the reference date")
    for subparser in (summary, tasks):
        subparser.add_argument("--as-of", type=reference_date, metavar="YYYY-MM-DD",
                               help="reference date for overdue tasks (default: local today)")
    return parser.parse_args(remaining), options


def run(args):
    if args.command == "index":
        return build_index(args.root)
    notes = load_index(args.root)
    if args.command == "search":
        return search(notes, " ".join(args.query))
    if args.command == "backlinks":
        return LinkGraph(notes).backlinks_for(args.target)
    if args.command == "report":
        return report(notes, args.as_of)
    if args.command == "todos":
        return open_todos(notes, args.as_of, args.overdue)


def print_report(result):
    stats = result["stats"]
    print(f"{stats['notes']} notes, {stats['words']} words, {stats['tags']} distinct tags")
    print(f"{stats['open_todos']} open todos, {stats['overdue']} overdue as of {result['as_of']}")
    tags = ", ".join(f"#{tag} ({count})" for tag, count in result["tag_counts"].items())
    print(f"Tags: {tags or '(none)'}")
    print(f"Orphans: {', '.join(result['orphans']) or '(none)'}")
    print(f"Broken links: {len(result['broken_links'])}")
    for link in result["broken_links"]:
        print(f"  {link['source']} -> [[{link['target']}]] ({link['reason']})")


def print_text(command, result):
    if command == "index":
        print(", ".join(f"{count} {name}" for name, count in result.items()))
    elif command == "search":
        if not result:
            print("No matching notes.")
        for row in result:
            print(f"{row['score']:>3}  {row['title']} ({row['path']})")
            if row["snippet"]:
                print(f"     {row['snippet']}")
    elif command == "backlinks":
        if not result:
            print("No notes.")
        for path, sources in result.items():
            print(f"{path} <- {', '.join(sources) or '(none)'}")
    elif command == "report":
        print_report(result)
    elif command == "todos":
        if not result:
            print("No matching open todos.")
        for task in result:
            flag = "overdue" if task["overdue"] else "open"
            print(f"{flag:7}  {task['path']}:{task['line']}  {task['text']}")


def main(argv=None):
    args, options = parse_args(argv)
    try:
        result = run(args)
    except (OSError, ValueError) as error:
        print(f"notevault: {error}", file=sys.stderr)
        return 1
    if options.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print_text(args.command, result)
    return 0
