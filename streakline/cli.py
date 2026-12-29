"""Command-line interface for StreakLine."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from dataclasses import replace
from datetime import date
from pathlib import Path

from .models import Checkin, Habit, parse_date, parse_name, parse_schedule, positive_int, sample_habits
from .reports import WINDOWS, Timeline, history, today_view
from .storage import Database, export_csv, import_csv, load_database, write_database


def _argument(parse):
    def checked(value):
        try:
            return parse(value)
        except ValueError as error:
            raise argparse.ArgumentTypeError(str(error)) from error
    return checked


def _habit_fields(child):
    frequency = child.add_mutually_exclusive_group()
    frequency.add_argument("--schedule", type=_argument(parse_schedule), metavar="DAYS",
                           help="daily (default), weekdays, weekends or e.g. mon,wed,fri")
    frequency.add_argument("--target-per-week", type=_argument(positive_int), metavar="N",
                           help="sum check counts toward a Monday-Sunday goal instead")
    child.add_argument("--notes", help="habit notes; use an empty string to clear")
    child.add_argument("--started", type=_argument(parse_date), metavar="YYYY-MM-DD",
                       help="first day (default on add: today)")


def build_parser():
    common = argparse.ArgumentParser(add_help=False, argument_default=argparse.SUPPRESS)
    common.add_argument("--db", type=Path, metavar="PATH", help="JSON database (default: ./streakline.json)")
    common.add_argument("--today", type=_argument(parse_date), metavar="YYYY-MM-DD", help="override the local date")
    common.add_argument("--json", action="store_true", help="print machine-readable JSON")
    parser = argparse.ArgumentParser(
        prog="streakline", description="Track habits, check-ins and streaks locally.",
        parents=[common], allow_abbrev=False,
    )
    commands = parser.add_subparsers(dest="command", required=True)

    def command(name, description, aliases=()):
        child = commands.add_parser(name, help=description, description=description, aliases=aliases,
                                    parents=[common], allow_abbrev=False)
        child.set_defaults(command=name)
        return child

    def one(name, description, aliases=(), optional=False):
        child = command(name, description, aliases)
        child.add_argument("habit", metavar="HABIT", nargs="?" if optional else None,
                           help="habit ID or exact name (case-insensitive)")
        return child

    add = command("add", "start a habit")
    add.add_argument("name", type=_argument(parse_name), metavar="NAME")
    _habit_fields(add)
    listing = command("list", "list active habits and streaks")
    one("show", "show one habit, streaks and full history")
    rename = one("rename", "change a habit's name")
    rename.add_argument("name", type=_argument(parse_name), metavar="NAME")
    edit = one("edit", "change habit details; schedule changes also rescore past days")
    edit.add_argument("--name", type=_argument(parse_name))
    _habit_fields(edit)
    one("archive", "hide a habit from active lists and reminders")
    one("unarchive", "restore an archived habit")
    delete = one("delete", "permanently delete a habit and its history")
    delete.add_argument("--yes", "--force", action="store_true", required=True, help="confirm permanent deletion")

    check = one("check", "record a check-in (default: today)")
    check.add_argument("--count", type=_argument(positive_int), default=1, metavar="N",
                       help="amount completed (default: 1)")
    skip = one("skip", "excuse a day without earning or breaking a streak")
    uncheck = one("uncheck", "remove a check-in or skip")
    for child in (check, skip, uncheck):
        child.add_argument("date", type=_argument(parse_date), metavar="YYYY-MM-DD", nargs="?")
    for child in (check, skip):
        child.add_argument("--note", default="", help="note for this date")
    one("history", "list checks and skips through today, newest first", optional=True)
    command("today", "show reminders, completions, skips and the last missed opportunities")
    stats = one("stats", "show streaks and completion rates for one or all active habits", optional=True)
    for child in (listing, stats):
        child.add_argument("--all", action="store_true", help="include archived habits")
    heatmap = one("heatmap", "show an ASCII calendar ending this week", ["calendar"])
    heatmap.add_argument("--weeks", type=_argument(positive_int), default=8, metavar="N",
                         help="weeks to display (default: 8)")

    exporter = command("export", "export all habits and check-ins to CSV", ["export-csv"])
    importer = command("import", "validate and append a CSV batch atomically", ["import-csv"])
    for child in (exporter, importer):
        child.add_argument("path", type=Path, metavar="PATH")
    sample = command("sample", "create a sample database for 2026-12-29")
    sample.add_argument("path", type=Path, nargs="?", metavar="PATH", help="destination (default: --db)")
    for child in (exporter, sample):
        child.add_argument("--force", action="store_true", help="replace existing data")
    return parser


def _changes(args) -> dict:
    changes = {key: getattr(args, key) for key in ("name", "started", "notes") if getattr(args, key) is not None}
    if args.schedule or args.target_per_week:
        changes.update(schedule=args.schedule, target_per_week=args.target_per_week)
    if args.command == "add":
        changes.setdefault("started", args.today)
    return changes


def _change(habit: Habit, args) -> tuple[str, Habit]:
    if args.command == "edit":
        return "edited", replace(habit, **args.changes)
    if args.command == "rename":
        return "renamed", replace(habit, name=args.name)
    if args.command in ("archive", "unarchive"):
        return args.command + "d", replace(habit, archived=args.command == "archive")
    when = args.date or args.today
    if args.command == "uncheck":
        return "unchecked", habit.uncheck(when)
    if when > args.today:
        raise ValueError(f"cannot record a future day ({when} is after {args.today})")
    if args.command == "skip":
        return "skipped", habit.log(Checkin(when, 0, args.note, skipped=True))
    return "checked", habit.log(Checkin(when, args.count, args.note))


def _report(database: Database, args) -> dict:
    today = args.today
    result = {"as_of": today.isoformat()}
    if args.command in ("show", "heatmap"):
        habit = database.get(args.habit)
        timeline = Timeline(habit, today)
        if args.command == "show":
            result["habit"] = {**habit.record(), **timeline.stats()}
        else:
            result.update(id=habit.id, name=habit.name, target_per_week=habit.target_per_week,
                          weeks=timeline.heatmap(args.weeks))
        return result
    if getattr(args, "habit", None) is not None:
        habits = [database.get(args.habit)]
    else:
        habits = database.ordered()
        if args.command in ("list", "stats") and not args.all:
            habits = [habit for habit in habits if not habit.archived]
    if args.command == "today":
        return today_view(habits, today)
    if args.command == "history":
        result["history"] = history(habits, today)
    else:
        result["habits"] = []
        for habit in habits:
            row = Timeline(habit, today).stats()
            if args.command == "list":
                del row["completion"]
                row["started"] = habit.started.isoformat()
            result["habits"].append(row)
    return result


def run(args) -> dict:
    path = args.path if args.command == "sample" and args.path is not None else args.db
    database = load_database(path)
    if args.command in ("list", "show", "history", "today", "stats", "heatmap"):
        return _report(database, args)
    if args.command == "export":
        export_csv(args.path, database, path, args.force)
        return {"exported": len(database.habits)}
    if args.command == "import":
        before = len(database.habits)
        database = import_csv(args.path, database)
        result = {"imported": len(database.habits) - before}
    elif args.command == "sample":
        if database.habits and not args.force:
            raise ValueError(f"refusing to overwrite {path}; use --force")
        database = Database()
        for habit in sample_habits():
            database.insert(habit)
        result = {"sampled": len(database.habits)}
    elif args.command == "add":
        habit = Habit(database.next_id, **args.changes)
        database.insert(habit)
        result = {"added": habit.id}
    else:
        habit = database.get(args.habit)
        if args.command == "delete":
            database.delete(habit.id)
            result = {"deleted": habit.id}
        else:
            action, changed = _change(habit, args)
            database.update(changed)
            result = {action: habit.id}
    write_database(path, database)
    return result


def _table(header, rows):
    if not rows:
        print("No matching records.")
        return
    lines = [header, *[[str(value) for value in row] for row in rows]]
    widths = [max(map(len, column)) for column in zip(*lines)]
    for line in lines:
        print("  ".join(cell.ljust(width) for cell, width in zip(line, widths)).rstrip())


def _schedule(row):
    return row["schedule"] or f"{row['target_per_week']}/week"


def _rates(row):
    cells = []
    for period in row["completion"].values():
        rate = period["rate_pct"]
        cells.append("-" if rate is None else f"{rate:.2f}% ({period['completed']}/{period['opportunities']})")
    return cells


def _display_today(result):
    print(f"Today: {result['as_of']}")
    for group in ("due", "done", "skipped", "missed"):
        print(f"{group.capitalize()} ({len(result[group])})")
        for row in result[group]:
            detail = f"  {row['date']}" if "date" in row else ""
            if "week_count" in row:
                period = "last week" if group == "missed" else "this week"
                detail += f"  {row['week_count']}/{row['target_per_week']} {period}"
            print(f"  {row['id']}  {row['name']}{detail}")


def _display_heatmap(result):
    print(f"{result['name']} through {result['as_of']}")
    print("Monday      M T W T F S S")
    for row in result["weeks"]:
        detail = ""
        if "count" in row:
            detail = f"  {row['count']}/{result['target_per_week']} {row['status']}"
        print(f"{row['monday']}  {' '.join(row['days'])}{detail}".rstrip())
    print("# checked  s skipped  x missed  ? due  - no daily goal")


def _display_history(entries):
    rows = []
    for entry in entries:
        note = entry["note"].replace("\r", "\\r").replace("\n", "\\n").replace("\t", "\\t")
        rows.append([entry["date"], entry["id"], entry["name"], "skip" if entry["skipped"] else entry["count"], note])
    _table(["DATE", "ID", "NAME", "COUNT", "NOTE"], rows)


def display(command: str, result: dict):
    if command == "today":
        _display_today(result)
    elif command == "heatmap":
        _display_heatmap(result)
    elif command == "history":
        _display_history(result["history"])
    elif command == "show":
        row = result["habit"]
        print(f"Habit {row['id']}: {row['name']} ({'archived' if row['archived'] else 'active'})")
        print(f"Started: {row['started']}  Schedule: {_schedule(row)}")
        print(f"Notes: {row['notes'] or '-'}")
        print(f"Through {result['as_of']}: {row['current_streak']} {row['streak_unit']} current, "
              f"{row['longest_streak']} best")
        _table([key.upper() for key in WINDOWS], [_rates(row)])
        if row["checkins"]:
            print("History")
            _display_history([dict(entry, id=row["id"], name=row["name"]) for entry in reversed(row["checkins"])])
    elif command in ("list", "stats"):
        print(f"Through {result['as_of']}")
        header = ["ID", "NAME", "SCHEDULE", "STATUS", "UNIT", "CURRENT", "BEST"]
        header.extend([key.upper() for key in WINDOWS] if command == "stats" else ["STARTED"])
        rows = []
        for row in result["habits"]:
            cells = [row["id"], row["name"], _schedule(row), "archived" if row["archived"] else "active",
                     row["streak_unit"], row["current_streak"], row["longest_streak"]]
            cells.extend(_rates(row) if command == "stats" else [row["started"]])
            rows.append(cells)
        _table(header, rows)
    else:
        action, number = next(iter(result.items()))
        if action in ("imported", "exported", "sampled"):
            print(f"{action} {number} habit{'s' if number != 1 else ''}")
        else:
            print(f"{action} habit {number}")


def main(argv=None):
    parser = build_parser()
    defaults = argparse.Namespace(db=Path("streakline.json"), today=date.today(), json=False)
    args = parser.parse_args(argv, namespace=defaults)
    if args.command in ("add", "edit"):
        args.changes = _changes(args)
        if not args.changes:
            parser.error("edit requires at least one field")
    try:
        result = run(args)
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            display(args.command, result)
        return 0
    except (OSError, ValueError, csv.Error) as error:
        print(f"streakline: {error}", file=sys.stderr)
        return 1
