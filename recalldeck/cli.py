"""Command-line interface for RecallDeck."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import defaultdict
from dataclasses import replace
from datetime import date
from pathlib import Path

from .models import Card, face, label, parse_date, positive_int, summary
from .srs import parse_grade
from .storage import Database, export_csv, import_csv, load_database, write_database


def _argument(parse):
    def checked(value):
        try:
            return parse(value)
        except ValueError as error:
            raise argparse.ArgumentTypeError(str(error)) from error
    return checked


def _tags(value: str) -> tuple[str, ...]:
    return tuple(label(part) for part in value.split(",")) if value else ()


def _grades(value: str) -> list[tuple[int, int]]:
    grades = []
    for line in value.splitlines():
        if not line.strip():
            continue
        for pair in line.split(","):
            card_id, separator, grade = pair.partition(":")
            if not separator:
                raise ValueError("expected ID:GRADE pairs separated by commas or newlines")
            grades.append((positive_int(card_id.strip()), parse_grade(grade)))
    if not grades:
        raise ValueError("expected at least one ID:GRADE pair")
    return grades


def build_parser():
    common = argparse.ArgumentParser(add_help=False, argument_default=argparse.SUPPRESS)
    common.add_argument("--db", type=Path, metavar="PATH", help="JSON database (default: ./recalldeck.json)")
    common.add_argument("--today", type=_argument(parse_date), metavar="YYYY-MM-DD", help="override the local date")
    common.add_argument("--json", action="store_true", help="print machine-readable JSON")
    parser = argparse.ArgumentParser(
        prog="recalldeck", description="Study local flashcards with spaced repetition.",
        parents=[common], allow_abbrev=False,
    )
    commands = parser.add_subparsers(dest="command", required=True)

    def command(name, description, aliases=()):
        child = commands.add_parser(name, help=description, description=description, aliases=aliases,
                                    parents=[common], allow_abbrev=False)
        child.set_defaults(command=name)
        return child

    def one(name, description):
        child = command(name, description)
        child.add_argument("id", type=_argument(positive_int), metavar="ID")
        return child

    add = command("add", "add a card, due today by default")
    add.add_argument("prompt", metavar="FRONT", type=_argument(face), nargs="?")
    add.add_argument("answer", metavar="BACK", type=_argument(face), nargs="?")
    add.add_argument("--due", type=_argument(parse_date), metavar="YYYY-MM-DD", help="initial due date")
    edit = one("edit", "change card content without resetting its schedule")
    for child in (add, edit):
        child.add_argument("--front", type=_argument(face))
        child.add_argument("--back", type=_argument(face))
        child.add_argument("--deck", type=_argument(label), help="deck name (default on add: Default)")
        tags = child.add_mutually_exclusive_group()
        tags.add_argument("--tags", type=_argument(_tags), help="comma-separated tags; use '' to clear")
        tags.add_argument("--tag", type=_argument(label), action="append", help="one tag; repeatable")

    listing = command("list", "list card prompts by ID, including suspended cards")
    status = listing.add_mutually_exclusive_group()
    status.add_argument("--suspended", action="store_true", help="only suspended cards")
    status.add_argument("--active", action="store_true", help="only active cards")
    status.add_argument("--due", action="store_true", help="only active cards due today or overdue")
    due = command("due", "show active prompts due through today, oldest first")
    due.set_defaults(due=True)
    for child in (listing, due):
        child.add_argument("--deck", type=_argument(label))
        child.add_argument("--tag", type=_argument(label))
        child.add_argument("--search", type=_argument(label), help="text on either side of a card")
    one("show", "reveal both sides, schedule and review history")
    one("suspend", "pause a card without changing its due date")
    one("resume", "return a suspended card to the queue")
    delete = one("delete", "permanently delete a card and its reviews")
    guard = delete.add_mutually_exclusive_group(required=True)
    guard.add_argument("--yes", action="store_true", help="confirm deletion")
    guard.add_argument("--confirm-id", type=_argument(positive_int), metavar="ID", help="repeat the card ID")

    review = command("review", "grade cards in a single batch (0-5 or again, hard, good, easy)")
    review.add_argument("--grades", type=_argument(_grades), action="extend", metavar="ID:GRADE,...")
    review.add_argument("--grades-file", type=Path, metavar="PATH", help="UTF-8 pairs separated by commas or lines")
    review.add_argument("--dry-run", action="store_true", help="preview next dates without saving")
    command("stats", "show per-deck and overall progress, retention and due forecasts")
    command("decks", "list decks with card counts")
    exporter = command("export", "export cards and review history to CSV", ["export-csv"])
    importer = command("import", "validate and append a CSV batch atomically", ["import-csv"])
    for child in (exporter, importer):
        child.add_argument("path", type=Path, metavar="PATH")
    exporter.add_argument("--force", action="store_true", help="replace an existing CSV")
    sample = command("sample", "create fixed sample cards for 2026-12-30")
    sample.add_argument("path", type=Path, nargs="?", metavar="PATH", help="destination instead of --db")
    sample.add_argument("--force", action="store_true", help="replace an existing valid database")
    return parser


def _changes(args, parser) -> dict:
    changes = {key: getattr(args, key) for key in ("deck", "front", "back", "tags") if getattr(args, key) is not None}
    if args.tag:
        changes["tags"] = tuple(args.tag)
    tags = changes.get("tags", ())
    if len({tag.casefold() for tag in tags}) != len(tags):
        parser.error("duplicate tag")
    if args.command == "add":
        for key, value in (("front", args.prompt), ("back", args.answer)):
            if value is not None and key in changes:
                parser.error(f"supply {key} only once")
            if value is not None:
                changes[key] = value
            if key not in changes:
                parser.error(f"add requires {key}")
        changes.setdefault("deck", "Default")
        changes.update(created=args.today, due=args.due or args.today)
    elif not changes:
        parser.error("edit requires at least one field")
    return changes


def _sample() -> Database:
    database = Database()
    today = date(2026, 12, 30)
    first = date(2026, 12, 28)
    start = date(2026, 11, 11)
    database.insert(Card(1, "Geography", "Capital of Kenya?", "Nairobi", first, first, ("capitals",)))
    database.insert(Card(2, "Geography", "Which ocean borders Peru?", "Pacific", today, today, ("oceans",)))
    database.insert(Card(3, "Science", "Chemical symbol for iron?", "Fe", today, today, ("elements",)))
    database.insert(Card(4, "Science", "Unit of electric current?", "Ampere", start, start, ("units",)))
    database.insert(Card(5, "Geography", "Capital of Laos?", "Vientiane", today, today, ("capitals",), suspended=True))
    for _ in range(4):
        database.review(4, 4, database.get(4).due)
    database.review(1, 4, first)
    return database


def _select(database: Database, args) -> list[Card]:
    cards = []
    for card in database.ordered():
        if args.deck and args.deck.casefold() != card.deck.casefold():
            continue
        if args.tag and not any(tag.casefold() == args.tag.casefold() for tag in card.tags):
            continue
        if args.search and not any(args.search.casefold() in side.casefold() for side in (card.front, card.back)):
            continue
        if args.due:
            if card.suspended or card.due > args.today:
                continue
        elif (args.suspended and not card.suspended) or (args.active and card.suspended):
            continue
        cards.append(card)
    if args.command == "due":
        cards.sort(key=lambda card: (card.due, card.id))
    return cards


def _report(database: Database, args) -> dict:
    result = {"as_of": args.today.isoformat()}
    if args.command in ("list", "due"):
        result["cards"] = [card.record() for card in _select(database, args)]
    elif args.command == "show":
        result["card"] = database.get(args.id).record()
        result["history"] = [entry.record() for entry in database.history if entry.card_id == args.id]
    else:
        groups = defaultdict(list)
        histories = defaultdict(list)
        for card in database.cards.values():
            groups[card.deck].append(card)
        if args.command == "stats":
            for entry in database.history:
                histories[database.get(entry.card_id).deck].append(entry)
            result["total"] = summary(list(database.cards.values()), database.history, args.today)
        result["decks"] = []
        for deck in sorted(groups, key=str.casefold):
            cards = groups[deck]
            if args.command == "stats":
                counts = summary(cards, histories[deck], args.today)
            else:
                suspended = sum(card.suspended for card in cards)
                counts = {"total": len(cards), "active": len(cards) - suspended, "suspended": suspended}
            result["decks"].append({"deck": deck, **counts})
    return result


def _review(database: Database, args) -> dict:
    grades = list(args.grades or [])
    if args.grades_file:
        grades.extend(_grades(args.grades_file.read_text(encoding="utf-8-sig")))
    seen = set()
    rows = []
    for card_id, grade in grades:
        if card_id in seen:
            raise ValueError(f"duplicate card id {card_id} in review batch")
        seen.add(card_id)
        entry = database.review(card_id, grade, args.today)
        rows.append({**entry.record(), "due": database.get(card_id).due.isoformat()})
    return {"dry_run": args.dry_run, "reviews": rows}


def run(args) -> dict:
    path = args.path if args.command == "sample" and args.path is not None else args.db
    database = load_database(path)
    if args.command in ("list", "due", "show", "decks", "stats"):
        return _report(database, args)
    if args.command == "export":
        export_csv(args.path, database, path, args.force)
        return {"exported": len(database.cards)}
    if args.command == "import":
        before = len(database.cards)
        database = import_csv(args.path, database)
        result = {"imported": len(database.cards) - before}
    elif args.command == "sample":
        if path.exists() and not args.force:
            raise ValueError(f"refusing to overwrite {path}; use --force")
        database = _sample()
        result = {"sampled": len(database.cards)}
    elif args.command == "review":
        result = _review(database, args)
        if args.dry_run:
            return result
    elif args.command == "add":
        card = Card(database.next_id, **args.changes)
        database.insert(card)
        result = {"added": card.id}
    else:
        card = database.get(args.id)
        if args.command == "delete":
            if not args.yes and args.confirm_id != card.id:
                raise ValueError("confirmation does not match the card id")
            database.delete(card.id)
            result = {"deleted": card.id}
        elif args.command == "edit":
            database.cards[card.id] = replace(card, **args.changes)
            result = {"edited": card.id}
        else:
            suspend = args.command == "suspend"
            database.cards[card.id] = replace(card, suspended=suspend)
            result = {"suspended" if suspend else "resumed": card.id}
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


def _display_stats(result):
    print(f"As of {result['as_of']}")
    rows = []
    for row in [*result["decks"], {"deck": "Total", **result["total"]}]:
        rate = "-" if not row["reviews"] else f"{row['retention_pct']:.2f}% ({row['passed']}/{row['reviews']})"
        rows.append([row["deck"], row["total"], row["suspended"], row["due_today"], row["overdue"],
                     row["new"], row["mature"], rate, row["forecast_7d"], row["forecast_14d"]])
    _table(["DECK", "TOTAL", "PAUSED", "TODAY", "OVERDUE", "NEW", "MATURE", "RETENTION", "NEXT 7D", "NEXT 14D"], rows)


def display(command: str, result: dict):
    if command in ("list", "due"):
        rows = []
        for card in result["cards"]:
            front = card["front"].replace("\r", "\\r").replace("\n", "\\n").replace("\t", "\\t")
            status = "paused" if card["suspended"] else "new" if card["last_grade"] is None else "active"
            rows.append([card["id"], card["deck"], card["due"], status, front, ", ".join(card["tags"])])
        _table(["ID", "DECK", "DUE", "STATUS", "FRONT", "TAGS"], rows)
    elif command == "show":
        card = result["card"]
        print(f"Card {card['id']}: {card['deck']} ({'suspended' if card['suspended'] else 'active'})")
        print(f"Front: {card['front']}")
        print(f"Back: {card['back']}")
        print(f"Tags: {', '.join(card['tags']) or '-'}")
        print(f"Created: {card['created']}  Due: {card['due']}  Interval: {card['interval']}d  Ease: {card['ease']:.2f}")
        grade = card["last_grade"] if card["last_grade"] is not None else "-"
        print(f"Repetitions: {card['repetitions']}  Lapses: {card['lapses']}  Last grade: {grade}")
        if result["history"]:
            _table(["DATE", "GRADE", "BEFORE", "AFTER"], [
                [entry["date"], entry["grade"], entry["interval_before"], entry["interval_after"]]
                for entry in result["history"]
            ])
    elif command == "review":
        if result["dry_run"]:
            print("Dry run: no changes saved.")
        _table(["ID", "GRADE", "BEFORE", "AFTER", "NEXT DUE"], [
            [entry["card_id"], entry["grade"], entry["interval_before"], entry["interval_after"], entry["due"]]
            for entry in result["reviews"]
        ])
    elif command == "stats":
        _display_stats(result)
    elif command == "decks":
        _table(["DECK", "TOTAL", "ACTIVE", "PAUSED"], [
            [row["deck"], row["total"], row["active"], row["suspended"]] for row in result["decks"]
        ])
    else:
        action, number = next(iter(result.items()))
        if action in ("sampled", "imported", "exported"):
            print(f"{action} {number} card{'s' if number != 1 else ''}")
        else:
            print(f"{action} card {number}")


def main(argv=None):
    parser = build_parser()
    defaults = argparse.Namespace(db=Path("recalldeck.json"), today=date.today(), json=False)
    args = parser.parse_args(argv, namespace=defaults)
    if args.command in ("add", "edit"):
        args.changes = _changes(args, parser)
    if args.command == "review" and not (args.grades or args.grades_file):
        parser.error("review requires --grades or --grades-file")
    try:
        result = run(args)
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            display(args.command, result)
        return 0
    except (OSError, ValueError, csv.Error) as error:
        print(f"recalldeck: {error}", file=sys.stderr)
        return 1
