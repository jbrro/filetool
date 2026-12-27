"""Command-line interface for IronLog."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from datetime import date
from decimal import DecimalException
from pathlib import Path

from .models import (
    UNITS, Session, exercise_name, parse_date, parse_rpe, parse_sets, positive_int, sample_sessions,
)
from .reports import personal_records, select, session_row, stats
from .storage import Database, check_destination, export_csv, import_csv, load_database, write_database


def _argument(parse):
    def checked(value):
        try:
            return parse(value)
        except ValueError as error:
            raise argparse.ArgumentTypeError(str(error)) from error
    return checked


def build_parser():
    parser = argparse.ArgumentParser(
        prog="ironlog", description="Log strength workouts and track progress locally.", allow_abbrev=False,
    )
    parser.add_argument("--db", type=Path, default=Path("ironlog.json"), help="JSON file (default: ./ironlog.json)")
    parser.add_argument("--json", action="store_true", help="print machine-readable output")
    commands = parser.add_subparsers(dest="command", required=True)

    def command(name, help_text, aliases=()):
        child = commands.add_parser(name, help=help_text, allow_abbrev=False, aliases=aliases)
        child.set_defaults(command=name)
        child.add_argument("--db", type=Path, default=argparse.SUPPRESS, help=argparse.SUPPRESS)
        child.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="print JSON")
        return child

    add = command("add", "log one exercise session")
    add.add_argument("--date", type=_argument(parse_date), default=date.today(), metavar="YYYY-MM-DD")
    add.add_argument("--sets", required=True, metavar="REPSxWEIGHT,...", help="e.g. 8x60,8x60,6x65")
    add.add_argument("--unit", choices=UNITS, default="kg", help="input weight unit (default: kg)")
    add.add_argument("--note", default="")
    add.add_argument("--rpe", type=_argument(parse_rpe), help="session effort, 1–10")

    listing = command("list", "list recent sessions, newest first")
    count = listing.add_mutually_exclusive_group()
    count.add_argument("--limit", type=_argument(positive_int), default=10, metavar="N", help="default: 10")
    count.add_argument("--all", action="store_true", help="show every match")
    show = command("show", "show one session including its note")
    delete = command("delete", "permanently remove a session")
    for child in (show, delete):
        child.add_argument("id", type=_argument(positive_int))

    pr = command("pr", "show the winning sets for three personal records per exercise")
    summary = command("stats", "summarize exercises and weekly training volume")
    summary.add_argument("--as-of", type=_argument(parse_date), default=date.today(), metavar="YYYY-MM-DD")
    summary.add_argument("--weeks", type=_argument(positive_int), default=4, metavar="N", help="default: 4")
    history = command("history", "track one exercise, oldest session first")
    for child in (add, history):
        name = child.add_mutually_exclusive_group(required=True)
        name.add_argument("name", type=_argument(exercise_name), nargs="?", metavar="EXERCISE")
        name.add_argument("--exercise", type=_argument(exercise_name))
    for child in (listing, pr, summary):
        child.add_argument("--exercise", type=_argument(exercise_name), help="exact name, ignoring case")
    for child in (listing, history):
        child.add_argument("--since", type=_argument(parse_date), metavar="YYYY-MM-DD", help="inclusive")
        child.add_argument("--until", type=_argument(parse_date), metavar="YYYY-MM-DD", help="inclusive")
    for child in (listing, show, pr, summary, history):
        child.add_argument("--unit", choices=UNITS, default="kg", help="display unit (default: kg)")

    exporter = command("export-csv", "export all sessions as CSV", aliases=["export"])
    importer = command("import-csv", "validate and append CSV sessions atomically", aliases=["import"])
    for child in (exporter, importer):
        child.add_argument("path", type=Path)
    sample = command("sample", "create a fixed example log", aliases=["demo"])
    sample.add_argument("path", type=Path, nargs="?", help="destination (default: --db)")
    for child in (exporter, sample):
        child.add_argument("--force", action="store_true", help="replace an existing destination")
    return parser


def _validate(args):
    if args.command in ("add", "history"):
        args.exercise = args.name or args.exercise
    if args.command == "add":
        args.sets = parse_sets(args.sets, args.unit)
    if args.command in ("list", "history") and args.since and args.until and args.since > args.until:
        raise ValueError("--since must be on or before --until")
    if args.command == "stats" and (args.weeks - 1) * 7 >= args.as_of.toordinal() - args.as_of.weekday():
        raise ValueError("--weeks extends before the first calendar week")


def run(args) -> dict:
    if args.command == "sample" and args.path is not None:
        args.db = args.path
    database = load_database(args.db)
    sessions = database.sessions
    if args.command == "sample":
        check_destination(args.db, args.force)
        sample = Database()
        for session in sample_sessions():
            sample.insert(session)
        write_database(args.db, sample)
        return {"sampled": len(sample.sessions)}
    if args.command == "add":
        session = Session(database.next_id, args.date, args.exercise, args.sets, args.note, args.rpe)
        database.insert(session)
        write_database(args.db, database)
        return {"added": session.id}
    if args.command in ("show", "delete"):
        if args.id not in sessions:
            raise ValueError(f"no session with id {args.id}")
        if args.command == "show":
            return {"unit": args.unit, "session": session_row(sessions[args.id], args.unit)}
        del sessions[args.id]
        write_database(args.db, database)
        return {"deleted": args.id}
    if args.command in ("list", "history"):
        matches = select(sessions.values(), args.exercise, args.since, args.until)
        if args.command == "list":
            matches.reverse()
            if not args.all:
                matches = matches[:args.limit]
        return {"unit": args.unit, "sessions": [session_row(item, args.unit) for item in matches]}
    if args.command == "pr":
        matches = select(sessions.values(), args.exercise)
        return {"unit": args.unit, "records": personal_records(matches, args.unit)}
    if args.command == "stats":
        return stats(sessions.values(), args.as_of, args.weeks, args.unit, args.exercise)
    if args.command == "export-csv":
        export_csv(args.path, database, args.db, args.force)
        return {"exported": len(sessions)}
    if args.command == "import-csv":
        merged = import_csv(args.path, database)
        write_database(args.db, merged)
        return {"imported": len(merged.sessions) - len(sessions)}
    raise ValueError(f"unknown command: {args.command}")


def _table(rows, columns=None):
    if not rows:
        print("No matching sessions.")
        return
    columns = columns or list(rows[0])
    lines = [[column.upper() for column in columns]]
    for row in rows:
        lines.append([str(row[key]) if row[key] is not None else "-" for key in columns])
    widths = [max(map(len, cells)) for cells in zip(*lines)]
    for line in lines:
        print("  ".join(cell.ljust(width) for cell, width in zip(line, widths)).rstrip())


def display(result: dict):
    if "unit" not in result:
        action, number = next(iter(result.items()))
        if action in ("added", "deleted"):
            print(f"{action} session {number}")
        else:
            print(f"{action} {number} session{'s' if number != 1 else ''}")
        return
    unit = result["unit"]
    if "weekly" in result:
        print(f"Through {result['as_of']} ({unit})")
        _table(result["exercises"])
        print(f"Weekly volume ({unit}, Monday start)")
        _table(result["weekly"])
    elif "session" in result:
        row = result["session"]
        print(f"Session {row['id']}: {row['date']}  {row['exercise']}")
        print(f"Sets: {row['sets']} {unit}")
        print(f"Volume: {row['volume']} {unit}  Best e1RM: {row['best_e1rm']} {unit}")
        print(f"RPE: {row['rpe'] or '-'}")
        print(f"Note: {row['note'] or '-'}")
    elif "records" in result:
        print(f"Personal records ({unit})")
        _table(result["records"])
    else:
        print(f"Sessions ({unit})")
        _table(result["sessions"], ("id", "date", "exercise", "sets", "rpe", "volume", "best_e1rm"))


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        _validate(args)
    except ValueError as error:
        parser.error(str(error))
    try:
        result = run(args)
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            display(result)
        return 0
    except (OSError, ValueError, csv.Error, DecimalException) as error:
        print(f"ironlog: {error}", file=sys.stderr)
        return 1
