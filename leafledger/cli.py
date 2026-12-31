"""Command-line interface for LeafLedger."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

from . import reports
from .models import TASKS, Plan, Plant, parse_date, positive_int, record
from .storage import Database, export_csv, import_csv, load_database, write_database


def _argument(parse):
    def checked(value):
        try:
            return parse(value)
        except ValueError as error:
            raise argparse.ArgumentTypeError(str(error)) from error
    return checked


def _label(value):
    if not value.strip() or not value.strip().isprintable():
        raise ValueError("expected a non-empty, single-line label")
    return value.strip()


def build_parser():
    common = argparse.ArgumentParser(add_help=False, argument_default=argparse.SUPPRESS)
    common.add_argument("--db", type=Path, metavar="PATH", help="JSON database (default: ./leafledger.json)")
    common.add_argument("--today", type=_argument(parse_date), metavar="YYYY-MM-DD", help="override the local date")
    common.add_argument("--json", action="store_true", help="print machine-readable JSON")
    parser = argparse.ArgumentParser(prog="leafledger", description="Track houseplant reminders and care offline.",
                                     parents=[common], allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)

    def command(name, description, aliases=()):
        child = commands.add_parser(name, help=description, description=description, aliases=aliases,
                                    parents=[common], allow_abbrev=False)
        child.set_defaults(command=name)
        return child

    def one(name, description):
        child = command(name, description)
        child.add_argument("id", type=_argument(positive_int), metavar="ID", help="plant ID")
        return child

    def task(name, description):
        child = one(name, description)
        child.add_argument("task", choices=TASKS)
        child.add_argument("--label", type=_argument(_label), help="required for custom tasks only")
        return child

    add = command("add", "add a plant")
    add.add_argument("name", type=_argument(_label), metavar="NAME")
    edit = one("edit", "change plant fields; use '' to clear an optional field")
    edit.add_argument("--name", type=_argument(_label), default=argparse.SUPPRESS)
    for child in (add, edit):
        child.add_argument("--species", type=str.strip, default=argparse.SUPPRESS)
        child.add_argument("--location", type=str.strip, default=argparse.SUPPRESS)
        child.add_argument("--notes", default=argparse.SUPPRESS)
        child.add_argument("--acquired", type=_argument(lambda value: parse_date(value) if value else None),
                           metavar="YYYY-MM-DD", default=argparse.SUPPRESS)
    one("archive", "hide a plant without deleting its schedules or log")
    one("unarchive", "return a plant to active reminders")
    remove = one("remove", "permanently remove a plant, its plans and its entire log")
    remove.add_argument("--yes", required=True, action="store_true", help="confirm plant and history deletion")

    plan = task("plan", "create a repeating care plan")
    plan.add_argument("--interval", type=_argument(positive_int), required=True, metavar="DAYS")
    plan.add_argument("--anchor", type=_argument(parse_date), metavar="YYYY-MM-DD", help="starting date (default: today)")
    plan.add_argument("--disabled", action="store_true", help="start with reminders paused")
    change = task("edit-plan", "change the interval or pause/resume a plan")
    change.add_argument("--interval", type=_argument(positive_int), metavar="DAYS", default=argparse.SUPPRESS)
    status = change.add_mutually_exclusive_group()
    status.add_argument("--enable", dest="enabled", action="store_true", default=argparse.SUPPRESS)
    status.add_argument("--disable", dest="enabled", action="store_false", default=argparse.SUPPRESS)
    snooze = task("snooze", "defer a reminder without moving its anchor, or clear the snooze")
    until = snooze.add_mutually_exclusive_group(required=True)
    until.add_argument("--until", type=_argument(parse_date), metavar="YYYY-MM-DD")
    until.add_argument("--clear", action="store_true")
    done = task("done", "log care and schedule from the completion date")
    done.add_argument("--date", type=_argument(parse_date), metavar="YYYY-MM-DD", help="default: today")
    done.add_argument("--amount", default="", type=str.strip, help="free text, e.g. 250ml")
    done.add_argument("--note", default="")
    retire = task("remove-plan", "permanently remove a plan but keep its care log")
    retire.add_argument("--yes", required=True, action="store_true", help="confirm plan removal")

    listing = command("list", "list active plants with their next reminders")
    show = one("show", "show a plant, all plans and recent care")
    show.add_argument("--limit", type=_argument(positive_int), default=5, help="recent entries (default: 5)")
    due = command("due", "show overdue tasks and tasks due today, oldest first")
    agenda = command("agenda", "show upcoming tasks starting today, excluding overdue tasks")
    agenda.add_argument("--days", type=_argument(positive_int), default=7, help="days including today (default: 7)")
    stats = command("stats", "summarize on-time care and overdue tasks")
    for child in (listing, due, agenda, stats):
        child.add_argument("--all", action="store_true", help="include archived plants")
    history = command("history", "list care entries, newest first", ("log",))
    history.add_argument("--plant", type=_argument(positive_int), metavar="ID")
    history.add_argument("--task", choices=TASKS)
    history.add_argument("--label", type=_argument(_label), help="filter by custom label")
    history.add_argument("--from", dest="start", type=_argument(parse_date), metavar="YYYY-MM-DD")
    history.add_argument("--to", dest="end", type=_argument(parse_date), metavar="YYYY-MM-DD")

    sample = command("sample", "create three example plants with schedules relative to today")
    sample.add_argument("path", type=Path, nargs="?", metavar="PATH", help="destination instead of --db")
    sample.add_argument("--force", action="store_true", help="replace a non-empty valid database")
    export = command("export", "export all plants, plans and log entries to CSV", ("export-csv",))
    export.add_argument("--force", action="store_true", help="replace an existing export")
    load = command("import", "append a complete CSV batch without renumbering", ("import-csv",))
    for child in (export, load):
        child.add_argument("path", type=Path, metavar="PATH")
    return parser


def _sample(today: date) -> Database:
    def offset(days):
        try:
            return today + timedelta(days=days)
        except OverflowError as error:
            raise ValueError("sample dates exceed the supported calendar") from error

    database = Database()
    database.add_plant(Plant(1, "Fern", "Boston fern", "Bathroom", "Keep soil lightly moist.", offset(-90)))
    database.add_plant(Plant(2, "Pothos", "Golden pothos", "Study", acquired=offset(-60)))
    database.add_plant(Plant(3, "Aloe", "Aloe vera", "Kitchen", acquired=offset(-30)))
    for plant_id, interval, start, last, amount in ((1, 4, -9, -6, "150ml"), (2, 7, -15, -7, "250ml"),
                                                   (3, 14, -21, -7, "80ml")):
        plan = Plan(plant_id, "water", interval, offset(start), offset(start))
        database.add_plan(plan)
        database.complete(plan, offset(last), today, amount)
    database.add_plan(Plan(1, "mist", 2, offset(-4), offset(-4), enabled=False))
    database.add_plan(Plan(2, "rotate", 7, offset(-4), offset(-4)))
    database.add_plan(Plan(2, "custom", 14, offset(-14), offset(-14), "Wipe leaves", snooze_until=offset(4)))
    return database


def _report(database: Database, args) -> dict:
    result = {"as_of": args.today.isoformat()}
    if args.command == "list":
        result["plants"] = reports.listing(database, args.all)
    elif args.command == "show":
        result.update(reports.show(database, args.id, args.limit))
    elif args.command in ("due", "agenda"):
        if args.command == "agenda":
            result["days"] = args.days
        result["tasks"] = reports.reminders(database, args.today, args.all, result.get("days"))
    elif args.command == "history":
        result["history"] = reports.history(database, args.plant, args.task, args.label, args.start, args.end)
    else:
        result.update(reports.stats(database, args.today, args.all))
    return result


def _update_plan(database: Database, args) -> dict:
    plant = database.get(args.id)
    if args.command == "plan":
        anchor = args.anchor or args.today
        plan = Plan(plant.id, args.task, args.interval, anchor, anchor, args.label or "", not args.disabled)
        database.add_plan(plan)
    else:
        plan = database.get_plan(plant.id, args.task, args.label or "")
        if args.command == "remove-plan":
            database.remove_plan(plan)
            return {"removed_plan": record(plan)}
        if args.command == "done":
            entry = database.complete(plan, args.date or args.today, args.today, args.amount, args.note)
            return {"done": {**record(entry), "on_time": entry.on_time},
                    "next_due": database.plans[plan.key].due.isoformat()}
        if args.command == "snooze":
            plan = plan.snooze(args.until, args.today)
        else:
            plan = replace(plan, **args.changes)
        database.plans[plan.key] = plan
    return {"plan": {**record(plan), "due": plan.due.isoformat()}}


def run(args) -> dict:
    path = args.path if args.command == "sample" and args.path else args.db
    database = load_database(path)
    if args.command in ("list", "show", "due", "agenda", "history", "stats"):
        return _report(database, args)
    if args.command == "export":
        export_csv(args.path, database, path, args.force)
        return {"exported": len(database.plants)}
    if args.command == "import":
        previous = len(database.plants)
        database = import_csv(args.path, database, args.today)
        result = {"imported": len(database.plants) - previous}
    elif args.command == "sample":
        if database.plants and not args.force:
            raise ValueError(f"refusing to overwrite {path}; use --force")
        database = _sample(args.today)
        result = {"sampled": len(database.plants)}
    elif args.command == "add":
        plant = Plant(database.next_id, **args.changes)
        database.add_plant(plant)
        result = {"added": plant.id}
    elif args.command in ("edit", "archive", "unarchive", "remove"):
        plant = database.get(args.id)
        if args.command == "remove":
            database.remove_plant(plant.id)
            result = {"removed": plant.id}
        elif args.command == "edit":
            database.plants[plant.id] = replace(plant, **args.changes)
            result = {"edited": plant.id}
        else:
            database.plants[plant.id] = replace(plant, archived=args.command == "archive")
            result = {args.command + "d": plant.id}
    else:
        result = _update_plan(database, args)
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


def _task(row):
    return f"custom:{row['label']}" if row["label"] else row["task"] or "-"


def _history(entries):
    rows = []
    for entry in entries:
        note = entry["note"].replace("\r", "\\r").replace("\n", "\\n").replace("\t", "\\t")
        rows.append([entry["date"], entry["plant_id"], entry["name"], _task(entry), entry["due"],
                     "on time" if entry["on_time"] else "late", entry["amount"] or "-", note])
    _table(["DATE", "ID", "PLANT", "TASK", "DUE", "RESULT", "AMOUNT", "NOTE"], rows)


def _stats(result):
    print(f"As of {result['as_of']}")
    rows = []
    for row in [*result["plants"], {"plant_id": "-", "name": "Total", **result["total"]}]:
        rate = "-" if not row["completions"] else f"{row['on_time_pct']:.2f}% ({row['on_time']}/{row['completions']})"
        worst = row["most_neglected"]
        task = f"{worst['name']}: {_task(worst)} ({worst['days_overdue']}d)" if worst else "-"
        rows.append([row["plant_id"], row["name"], row["completions"], rate, row["overdue"], task])
    _table(["ID", "PLANT", "DONE", "ON TIME", "OVERDUE", "MOST NEGLECTED"], rows)


def display(command: str, result: dict):
    if command == "list":
        _table(["ID", "PLANT", "LOCATION", "STATUS", "NEXT DUE", "TASK"], [
            [row["id"], row["name"], row["location"] or "-", "archived" if row["archived"] else "active",
             row["next_due"] or "-", _task(row)] for row in result["plants"]
        ])
    elif command == "show":
        plant = result["plant"]
        print(f"Plant {plant['id']}: {plant['name']} ({'archived' if plant['archived'] else 'active'})")
        print(f"Species: {plant['species'] or '-'}  Location: {plant['location'] or '-'}  Acquired: {plant['acquired'] or '-'}")
        print(f"Notes: {plant['notes'] or '-'}")
        print("Plans:")
        _table(["TASK", "DAYS", "START", "ANCHOR", "SNOOZE", "DUE", "STATUS"], [
            [_task(row), row["interval"], row["start"], row["anchor"], row["snooze_until"] or "-", row["due"],
             "enabled" if row["enabled"] else "disabled"] for row in result["plans"]
        ])
        print("Recent care:")
        _history(result["history"])
    elif command in ("due", "agenda"):
        heading, field = ("OVERDUE", "days_overdue") if command == "due" else ("IN", "days_until")
        _table(["DUE", heading, "ID", "PLANT", "LOCATION", "TASK"], [
            [row["due"], f"{row[field]}d", row["plant_id"], row["name"], row["location"] or "-", _task(row)]
            for row in result["tasks"]
        ])
    elif command == "history":
        _history(result["history"])
    elif command == "stats":
        _stats(result)
    elif command == "done":
        entry = result["done"]
        print(f"done {_task(entry)} for plant {entry['plant_id']} on {entry['date']}; next due {result['next_due']}")
    elif command == "remove-plan":
        plan = result["removed_plan"]
        print(f"removed {_task(plan)} plan for plant {plan['plant_id']}; history kept")
    elif "plan" in result:
        plan = result["plan"]
        status = f"due {plan['due']}" if plan["enabled"] else "disabled"
        print(f"plant {plan['plant_id']}: {_task(plan)} every {plan['interval']}d; {status}")
    else:
        action, number = next(iter(result.items()))
        if action in ("sampled", "imported", "exported"):
            print(f"{action} {number} plant{'s' if number != 1 else ''}")
        else:
            print(f"{action} plant {number}")


def main(argv=None):
    parser = build_parser()
    defaults = argparse.Namespace(db=Path("leafledger.json"), today=date.today(), json=False)
    args = parser.parse_args(argv, namespace=defaults)
    if args.command in ("add", "edit", "edit-plan"):
        names = ("name", "species", "location", "notes", "acquired")
        if args.command == "edit-plan":
            names = ("interval", "enabled")
        args.changes = {name: getattr(args, name) for name in names if hasattr(args, name)}
        if not args.changes:
            parser.error(f"{args.command} requires at least one change")
    if args.command == "history" and args.label:
        if args.task not in (None, "custom"):
            parser.error("--label is only for custom tasks")
        args.task = "custom"
    try:
        result = run(args)
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            display(args.command, result)
        return 0
    except (OSError, ValueError, csv.Error) as error:
        print(f"leafledger: {error}", file=sys.stderr)
        return 1
