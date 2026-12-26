"""Command-line interface for the local subscription tracker."""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date
from pathlib import Path

from .data import (
    CYCLES,
    add_subscription,
    advance_subscription,
    cancel_subscription,
    csv_text,
    due_items,
    ics_text,
    import_csv,
    list_items,
    load_database,
    parse_amount,
    parse_date,
    parse_nonnegative_int,
    remove_subscription,
    report_data,
    write_database,
)


def reference_date(value):
    try:
        return parse_date(value, "date")
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from error


def nonnegative_int(value):
    try:
        return parse_nonnegative_int(value, "number")
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from error


def amount(value):
    try:
        return parse_amount(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from error


def build_parser():
    parser = argparse.ArgumentParser(
        prog="subwatch", description="Track local subscriptions and free-trial renewals."
    )
    parser.add_argument("--db", type=Path, default=Path("subwatch.json"), help="JSON database path")
    parser.add_argument("--json", action="store_true", help="emit JSON for list, due and report")
    commands = parser.add_subparsers(dest="command", required=True)

    add = commands.add_parser("add", help="add an active subscription")
    add.add_argument("name")
    add.add_argument("--price", required=True, type=amount, metavar="AMOUNT")
    add.add_argument("--cycle", required=True, choices=CYCLES)
    add.add_argument("--next", required=True, type=reference_date, metavar="YYYY-MM-DD")
    add.add_argument("--currency", default="USD")
    add.add_argument("--trial-end", type=reference_date, metavar="YYYY-MM-DD")
    add.add_argument("--cancel-url")
    add.add_argument("--note")
    add.add_argument("--remind-days", type=nonnegative_int, metavar="N")

    listing = commands.add_parser("list", help="list subscriptions by next charge")
    listing.add_argument("--all", action="store_true", help="include cancelled records")
    listing.add_argument("--as-of", type=reference_date, metavar="YYYY-MM-DD")

    due = commands.add_parser("due", help="show renewals or trials due soon")
    due.add_argument("--within", type=nonnegative_int, default=7, metavar="N")
    due.add_argument("--as-of", type=reference_date, metavar="YYYY-MM-DD")

    cancel = commands.add_parser("cancel", help="mark an active subscription cancelled")
    cancel.add_argument("name")
    cancel.add_argument("--as-of", type=reference_date, metavar="YYYY-MM-DD")

    remove = commands.add_parser("remove", help="delete a subscription record")
    remove.add_argument("name")

    report = commands.add_parser("report", help="summarize active and cancelled subscriptions")
    report.add_argument("--as-of", type=reference_date, metavar="YYYY-MM-DD")

    advance = commands.add_parser("advance", help="move the next charge forward one cycle")
    advance.add_argument("name")

    ics = commands.add_parser("export-ics", help="export active events as iCalendar")
    ics.add_argument("path", type=Path)
    ics.add_argument("--as-of", type=reference_date, metavar="YYYY-MM-DD")
    ics.add_argument("--remind-days", type=nonnegative_int, default=3, metavar="N")
    ics.add_argument("--force", action="store_true", help="overwrite an existing file")

    import_command = commands.add_parser("import-csv", help="import and validate CSV rows")
    import_command.add_argument("path", type=Path)

    export_command = commands.add_parser("export-csv", help="export all records as CSV")
    export_command.add_argument("path", type=Path)
    export_command.add_argument("--force", action="store_true", help="overwrite an existing file")

    for command in commands.choices.values():
        command.add_argument("--db", type=Path, default=argparse.SUPPRESS, help=argparse.SUPPRESS)
        if command.prog.endswith((" list", " due", " report")):
            command.add_argument("--json", action="store_true", default=argparse.SUPPRESS,
                                 help="emit JSON instead of a table")
    return parser


def _as_of(value):
    return value or date.today()


def _output_json(payload):
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))


def _print_table(headers, rows):
    if not rows:
        print("No matching subscriptions.")
        return
    widths = [len(header) for header in headers]
    for row in rows:
        for index, value in enumerate(row):
            widths[index] = max(widths[index], len(str(value)))
    print("  ".join(header.ljust(widths[index]) for index, header in enumerate(headers)))
    print("  ".join("-" * width for width in widths))
    for row in rows:
        print("  ".join(str(value).ljust(widths[index]) for index, value in enumerate(row)))


def _print_list(items):
    rows = []
    for item in items:
        trial = "TRIAL" if item["trial"] else ""
        status = "CANCELLED" if item["cancelled"] else trial
        rows.append((
            item["name"],
            item["next"],
            item["days_left"],
            f"{item['price']} {item['currency']}/{item['cycle']}",
            status,
        ))
    _print_table(("NAME", "NEXT", "DAYS", "PRICE/CYCLE", "STATUS"), rows)


def _print_due(items):
    rows = []
    for item in items:
        dates = ", ".join(event["date"] for event in item["events"])
        days = ", ".join(str(event["days"]) for event in item["events"])
        status = "; ".join(event["status"] for event in item["events"])
        rows.append((item["name"], dates, days, status))
    _print_table(("NAME", "EVENT DATE", "DAYS", "STATUS"), rows)


def _print_report(result):
    counts = result["counts"]
    print(
        f"As of {result['as_of']}: active={counts['active']} "
        f"cancelled={counts['cancelled']} trials={counts['trials']}"
    )
    for currency, totals in result["totals"].items():
        print(f"{currency}: monthly={totals['monthly']} yearly={totals['yearly']}")
    next_charge = result["next_charge"]
    if next_charge is None:
        print("Next upcoming charge: none")
    else:
        print(
            f"Next upcoming charge: {next_charge['name']} on {next_charge['date']} "
            f"({next_charge['currency']})"
        )


def _write_new_file(path, contents, force=False):
    if path.exists() and not force:
        raise ValueError(f"refusing to overwrite existing file {path}; use --force")
    parent = path.parent if path.parent != Path("") else Path(".")
    temporary = None
    try:
        import tempfile

        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="", dir=parent,
            prefix=f".{path.name}.", suffix=".tmp", delete=False
        ) as handle:
            temporary = Path(handle.name)
            handle.write(contents)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except OSError:
        if temporary is not None:
            try:
                temporary.unlink()
            except OSError:
                pass
        raise


def run(args):
    db_path = Path(args.db)
    database = load_database(db_path)
    as_of = _as_of(getattr(args, "as_of", None))

    if args.command == "add":
        record = add_subscription(
            database, args.name, args.price, args.cycle, args.next, args.currency,
            args.trial_end, args.cancel_url, args.note, args.remind_days,
        )
        write_database(db_path, database)
        print(f"added {record['name']} ({record['id']})")
        return 0
    if args.command == "list":
        items = list_items(database, as_of, args.all)
        if args.json:
            _output_json({"as_of": as_of.isoformat(), "subscriptions": items})
        else:
            _print_list(items)
        return 0
    if args.command == "due":
        items = due_items(database, as_of, args.within)
        if args.json:
            _output_json({"as_of": as_of.isoformat(), "within": args.within, "subscriptions": items})
        else:
            _print_due(items)
        return 1 if any(item["overdue_or_today"] for item in items) else 0
    if args.command == "cancel":
        record = cancel_subscription(database, args.name, as_of)
        write_database(db_path, database)
        print(f"cancelled {record['name']} on {record['cancelled_date']}")
        return 0
    if args.command == "remove":
        record = remove_subscription(database, args.name)
        write_database(db_path, database)
        print(f"removed {record['name']}")
        return 0
    if args.command == "report":
        result = report_data(database, as_of)
        if args.json:
            _output_json(result)
        else:
            _print_report(result)
        return 0
    if args.command == "advance":
        record = advance_subscription(database, args.name)
        write_database(db_path, database)
        print(f"advanced {record['name']} to {record['next']}")
        return 0
    if args.command == "export-ics":
        contents = ics_text(database, args.remind_days)
        _write_new_file(args.path, contents, args.force)
        print(f"wrote {args.path}")
        return 0
    if args.command == "import-csv":
        merged = import_csv(args.path, database)
        write_database(db_path, merged)
        print(f"imported {len(merged['subscriptions']) - len(database['subscriptions'])} records")
        return 0
    if args.command == "export-csv":
        _write_new_file(args.path, csv_text(database), args.force)
        print(f"wrote {args.path}")
        return 0
    raise ValueError(f"unknown command {args.command}")


def main(argv=None):
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
        return run(args)
    except (OSError, ValueError, OverflowError) as error:
        print(f"subwatch: {error}", file=sys.stderr)
        return 1
