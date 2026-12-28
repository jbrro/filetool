"""Command-line interface for ShelfLife."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from dataclasses import fields, replace
from datetime import date
from decimal import DecimalException
from pathlib import Path

from .models import (
    STATUSES, Item, nonnegative_int, parse_date, parse_decimal, positive_int, positive_quantity,
    sample_items, text,
)
from .reports import expiring, item_row, select, shopping, stats
from .storage import Database, export_csv, import_csv, load_database, write_database


def _argument(parse, clearable=False):
    def checked(value):
        if clearable and value == "":
            return None
        try:
            return parse(value)
        except ValueError as error:
            raise argparse.ArgumentTypeError(str(error)) from error
    return checked


def _item_arguments(child, adding):
    name = _argument(lambda value: text(value, "name"))
    if adding:
        names = child.add_mutually_exclusive_group(required=True)
        names.add_argument("item_name", type=name, nargs="?", metavar="NAME")
        names.add_argument("--name", type=name)
    else:
        child.add_argument("--name", type=name, default=argparse.SUPPRESS)

    def field(*flags, parse=str, clearable=False, **options):
        child.add_argument(*flags, type=_argument(parse, clearable and not adding),
                           default=argparse.SUPPRESS, **options)

    field("--location", parse=lambda value: text(value, "location").casefold(),
          help="fridge, freezer, pantry (default), other or a custom location")
    field("--category", parse=lambda value: text(value, "category", optional=True))
    field("--qty", "--quantity", dest="quantity", parse=positive_quantity, metavar="N", help="remaining (default: 1)")
    field("--unit", parse=lambda value: text(value, "unit"), help="e.g. g, ml, pcs (default: pcs)")
    field("--expiry", parse=parse_date, clearable=True, metavar="YYYY-MM-DD", help="printed expiry")
    field("--opened", parse=parse_date, clearable=True, metavar="YYYY-MM-DD")
    field("--use-within", "--use-within-days", dest="use_within_days", parse=positive_int, clearable=True,
          metavar="DAYS", help="days after opening")
    field("--price", parse=lambda value: parse_decimal(value, "price"), clearable=True,
          help="total price for the original quantity")
    field("--low-threshold", parse=lambda value: parse_decimal(value, "low threshold"), clearable=True,
          help="add to shopping at or below this quantity")
    field("--note")
    field("--added", "--date", parse=parse_date, metavar="YYYY-MM-DD")


def build_parser():
    parser = argparse.ArgumentParser(
        prog="shelflife", description="Track pantry stock, expiry dates and waste locally.", allow_abbrev=False,
    )
    parser.add_argument("--db", type=Path, default=Path("shelflife.json"), help="JSON file (default: ./shelflife.json)")
    parser.add_argument("--json", action="store_true", help="print machine-readable output")
    parser.add_argument("--today", type=_argument(parse_date), default=date.today(), metavar="YYYY-MM-DD",
                        help="override the local date")
    commands = parser.add_subparsers(dest="command", required=True)

    def command(name, help_text, aliases=()):
        child = commands.add_parser(name, help=help_text, allow_abbrev=False, aliases=aliases)
        child.set_defaults(command=name)
        child.add_argument("--db", type=Path, default=argparse.SUPPRESS, help=argparse.SUPPRESS)
        child.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="print JSON")
        child.add_argument("--today", type=_argument(parse_date), default=argparse.SUPPRESS, metavar="YYYY-MM-DD",
                           help="override the local date")
        return child

    _item_arguments(command("add", "add one batch of food"), adding=True)
    listing = command("list", "list items by effective expiry")
    listing.add_argument("--location", type=_argument(lambda value: text(value, "location")))
    listing.add_argument("--category", type=_argument(lambda value: text(value, "category")))
    listing.add_argument("--status", choices=(*STATUSES, "all"), default="active")
    listing.add_argument("--search", type=_argument(lambda value: text(value, "search")), help="name, category or note")

    show = command("show", "show one item and its history")
    update = command("update", "correct item fields; use an empty string to clear optional fields")
    opened = command("open", "record the date first opened")
    use = command("use", "use some or all of an item")
    waste = command("waste", "discard some or all of an item")
    delete = command("delete", "permanently remove an item and its history")
    for child in (show, update, opened, use, waste, delete):
        child.add_argument("id", type=_argument(positive_int), metavar="ID")
    _item_arguments(update, adding=False)
    for child in (opened, use, waste):
        child.add_argument("--date", type=_argument(parse_date), metavar="YYYY-MM-DD", help="default: today")
    opened.add_argument("--use-within", "--use-within-days", type=_argument(positive_int), metavar="DAYS")
    for child in (use, waste):
        child.add_argument("--qty", "--quantity", type=_argument(positive_quantity), metavar="N",
                           help="default: all left")

    due = command("expiring", "group expired and soon-to-expire stock")
    due.add_argument("--days", type=_argument(nonnegative_int), default=7, metavar="N", help="default: 7")
    first = command("use-first", "rank active items, expired first")
    first.add_argument("--limit", type=_argument(positive_int), metavar="N", help="show only the first N items")
    command("shopping", "show low stock and recently finished items to replace")
    command("stats", "summarize inventory, consumption and waste")
    exporter = command("export-csv", "export all items and history as CSV", aliases=["export"])
    importer = command("import-csv", "validate and append CSV items atomically", aliases=["import"])
    for child in (exporter, importer):
        child.add_argument("path", type=Path)
    sample = command("sample", "create a fixed example inventory", aliases=["demo"])
    sample.add_argument("path", type=Path, nargs="?", help="destination (default: --db)")
    for child in (exporter, sample):
        child.add_argument("--force", action="store_true", help="replace an existing destination")
    return parser


def _change_item(item: Item, args) -> tuple[str, Item]:
    if args.command == "update":
        if "quantity" in args.changes and not item.quantity:
            raise ValueError("cannot restock a finished item; add a new item")
        return "updated", replace(item, **args.changes)
    if args.command == "open":
        if not item.quantity:
            raise ValueError(f"item {item.id} is already finished")
        if item.opened:
            raise ValueError(f"item {item.id} is already open; use update to correct the date")
        return "opened", replace(item, opened=args.date or args.today,
                                 use_within_days=args.use_within or item.use_within_days)
    kind = "used" if args.command == "use" else "wasted"
    return kind, item.consume(kind, args.date or args.today, args.qty)


def run(args) -> dict:
    if args.command == "sample" and args.path is not None:
        args.db = args.path
    database = load_database(args.db)
    items = database.items
    if args.command in ("list", "use-first"):
        if args.command == "list":
            matches = select(items.values(), args.location, args.category, args.status, args.search)
        else:
            matches = select(items.values())[:args.limit]
        return {"as_of": args.today.isoformat(), "items": [item_row(item, args.today) for item in matches]}
    if args.command == "expiring":
        return expiring(items.values(), args.today, args.days)
    if args.command == "shopping":
        return shopping(items.values(), args.today)
    if args.command == "stats":
        return stats(items.values(), args.today)
    if args.command == "export-csv":
        export_csv(args.path, database, args.db, args.force)
        return {"exported": len(items)}
    if args.command == "import-csv":
        database = import_csv(args.path, database, args.today)
        result = {"imported": len(database.items) - len(items)}
    elif args.command == "sample":
        if items and not args.force:
            raise ValueError(f"refusing to overwrite {args.db}; use --force")
        database = Database()
        for item in sample_items():
            database.insert(item)
        result = {"sampled": len(database.items)}
    elif args.command == "add":
        item = Item(database.next_id, **args.changes)
        database.insert(item)
        result = {"added": item.id}
    else:
        if args.id not in items:
            raise ValueError(f"no item with id {args.id}")
        if args.command == "show":
            return {"item": item_row(items[args.id], args.today)}
        if args.command == "delete":
            del items[args.id]
            result = {"deleted": args.id}
        else:
            action, items[args.id] = _change_item(items[args.id], args)
            result = {action: args.id}
    write_database(args.db, database)
    return result


def _table(rows, columns=None):
    if not rows:
        print("No matching items.")
        return
    columns = columns or list(rows[0])
    labels = {"effective_expiry": "EXPIRES", "days_left": "DAYS", "quantity": "QTY", "low_threshold": "LOW"}
    lines = [[labels.get(column, column.upper()) for column in columns]]
    for row in rows:
        lines.append([str(row[key]) if row[key] not in (None, "") else "-" for key in columns])
    widths = [max(map(len, cells)) for cells in zip(*lines)]
    for line in lines:
        print("  ".join(cell.ljust(width) for cell, width in zip(line, widths)).rstrip())


def _display_stats(result):
    print(f"Through {result['as_of']}")
    for label, key in (("Location", "by_location"), ("Status", "by_status")):
        counts = "  ".join(f"{name}: {count}" for name, count in result[key].items())
        print(f"{label}: {counts or '-'}")
    money = []
    quantities = []
    for period, totals in result["periods"].items():
        money.append({
            "period": period, "used_value": totals["used_value"], "wasted_value": totals["wasted_value"],
            "waste_rate_pct": totals["value_waste_rate_pct"],
        })
        for unit, row in totals["by_unit"].items():
            quantities.append({"period": period, "unit": unit, **row})
    _table(money)
    if quantities:
        _table(quantities)


def display(result: dict):
    columns = ("id", "name", "location", "category", "quantity", "unit", "effective_expiry", "days_left", "status")
    if "periods" in result:
        _display_stats(result)
    elif "expired" in result:
        print(f"Expired (before {result['as_of']})")
        _table(result["expired"], columns)
        print("Today")
        _table(result["today"], columns)
        print(f"Within {result['days']} days")
        _table(result["within"], columns)
    elif "items" in result:
        rows = result["items"]
        if rows and "reason" in rows[0]:
            columns = ("id", "name", "location", "quantity", "unit", "low_threshold", "reason")
        _table(rows, columns)
    elif "item" in result:
        row = result["item"]
        print(f"Item {row['id']}: {row['name']} ({row['status']})")
        for key, value in row.items():
            if key not in ("id", "name", "status", "history"):
                print(f"{key.replace('_', ' ').capitalize()}: {value if value not in (None, '') else '-'}")
        if row["history"]:
            print("History")
            _table(row["history"])
    else:
        action, number = next(iter(result.items()))
        if action in ("imported", "exported", "sampled"):
            print(f"{action} {number} item{'s' if number != 1 else ''}")
        else:
            print(f"{action} item {number}")


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command in ("add", "update"):
        args.changes = {field.name: vars(args)[field.name] for field in fields(Item)
                        if field.name != "id" and field.name in vars(args)}
        if args.command == "add":
            args.changes["name"] = args.item_name or args.name
            args.changes.setdefault("added", args.today)
        elif not args.changes:
            parser.error("update requires at least one field")
    try:
        result = run(args)
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            display(result)
        return 0
    except (OSError, ValueError, csv.Error, DecimalException) as error:
        print(f"shelflife: {error}", file=sys.stderr)
        return 1
