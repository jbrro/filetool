"""Command-line interface for GiftStash."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

from . import reports
from .models import STATUSES, Gift, Idea, Occasion, Person, cents, money, number, parse_date, positive_int, record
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
    common.add_argument("--db", type=Path, metavar="PATH", help="JSON database (default: ./giftstash.json)")
    common.add_argument("--today", type=_argument(parse_date), metavar="YYYY-MM-DD", help="override the local date")
    common.add_argument("--json", action="store_true", help="print machine-readable JSON")
    parser = argparse.ArgumentParser(prog="giftstash", description="Track gift ideas, occasions and giving offline.",
                                     parents=[common], allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)

    def command(name, description, aliases=()):
        child = commands.add_parser(name, description=description, help=description, parents=[common],
                                    aliases=aliases, allow_abbrev=False)
        child.set_defaults(command=name)
        return child

    def named(name, description):
        child = command(name, description)
        child.add_argument("person", type=_argument(_label), metavar="NAME", help="person's name (case-insensitive)")
        return child

    add = named("add", "add a person")
    edit = named("edit", "edit a person; use '' to clear an optional field")
    edit.add_argument("--name", type=_argument(_label), default=argparse.SUPPRESS)
    for child in (add, edit):
        child.add_argument("--relationship", type=str.strip, default=argparse.SUPPRESS)
        child.add_argument("--notes", default=argparse.SUPPRESS)
        child.add_argument("--birthday", metavar="MM-DD|YYYY-MM-DD", default=argparse.SUPPRESS)
        child.add_argument("--birthday-lead", type=_argument(number), default=argparse.SUPPRESS, metavar="DAYS")
        for flag in ("budget", "birthday-budget"):
            child.add_argument(f"--{flag}", dest=flag.replace("-", "_") + "_cents", metavar="AMOUNT",
                               type=_argument(lambda value: cents(value) if value else None), default=argparse.SUPPRESS)
    named("archive", "hide someone from list, upcoming and stats")
    named("unarchive", "restore someone to active views")
    remove = named("remove", "permanently delete a person, their occasions, ideas and given history")
    remove.add_argument("--yes", required=True, action="store_true", help="confirm deletion including history")

    event = named("occasion", "schedule an annual (MM-DD) or one-off (YYYY-MM-DD) occasion")
    event.add_argument("label", type=_argument(_label))
    event.add_argument("when", metavar="MM-DD|YYYY-MM-DD")
    event.add_argument("--lead", type=_argument(number), default=14, help="buy this many days early (default: 14)")
    event.add_argument("--budget", type=_argument(cents), help="override this person's budget")
    event.add_argument("--replace", action="store_true", help="replace an existing schedule and its settings")
    retire = named("remove-occasion", "remove a custom occasion without deleting ideas or history")
    retire.add_argument("label", type=_argument(_label))
    retire.add_argument("--yes", required=True, action="store_true")

    idea = named("idea", "capture a gift idea")
    idea.add_argument("title", type=_argument(_label))
    idea.add_argument("--price", type=_argument(cents), help="estimated price, e.g. 29.99")
    idea.add_argument("--source", type=str.strip, default="", help="where seen, shop or link")
    idea.add_argument("--why", default="", help="why it fits")
    idea.add_argument("--detail", type=str.strip, default="", help="size, color or other detail")
    idea.add_argument("--occasion", type=_argument(_label), help="free label, e.g. birthday or thank-you")
    status = command("status", "move an idea forward or drop it")
    status.add_argument("id", type=_argument(positive_int), metavar="ID", help="idea ID")
    status.add_argument("status", choices=STATUSES[1:])
    status.add_argument("--price", type=_argument(cents), help="price paid or final gift price")
    status.add_argument("--hide", type=str.strip, help="hiding place when bought or wrapped")
    status.add_argument("--occasion", type=_argument(_label), help="purchase or gift occasion")
    status.add_argument("--date", type=_argument(parse_date), metavar="YYYY-MM-DD", help="purchase or given date")

    listing = command("list", "list people with next occasions and live idea counts")
    named("show", "show one person's ideas, occasions, given history and spending")
    ideas = command("ideas", "filter all gift ideas")
    ideas.add_argument("--person", type=_argument(_label), metavar="NAME")
    ideas.add_argument("--status", choices=STATUSES)
    ideas.add_argument("--occasion", type=_argument(_label))
    ideas.add_argument("--max-price", type=_argument(cents), help="maximum final, paid or estimated price")
    history = command("history", "list gifts given, newest first")
    history.add_argument("person", type=_argument(_label), metavar="NAME", nargs="?")
    upcoming = command("upcoming", "see upcoming occasions and buy-by dates")
    upcoming.add_argument("--days", type=_argument(positive_int), default=30, help="days including today (default: 30)")
    stats = command("stats", "summarize ideas, spending, budgets and upcoming occasions")
    for child in (listing, upcoming, stats):
        child.add_argument("--all", action="store_true", help="include archived people")
    search = command("search", "search people, notes and ideas")
    search.add_argument("query", type=_argument(_label))

    sample = command("sample", "create example people and occasions relative to today")
    sample.add_argument("path", type=Path, nargs="?", help="destination instead of --db")
    sample.add_argument("--force", action="store_true", help="replace a non-empty valid database")
    export = command("export", "export the whole collection to CSV", ("export-csv",))
    export.add_argument("--force", action="store_true", help="replace an existing export")
    load = command("import", "append a complete CSV collection without renumbering", ("import-csv",))
    for child in (export, load):
        child.add_argument("path", type=Path, metavar="PATH")
    return parser


def sample_database(today: date) -> Database:
    def day(offset):
        return today + timedelta(days=offset)

    people = [Person(1, "Maya", "sister", day(5).isoformat()[5:], "Sketches on hikes", 4500, 10),
              Person(2, "Leo", "friend", budget_cents=5000), Person(3, "Nora", "partner", budget_cents=7500)]
    events = [Occasion(2, "housewarming", day(12).isoformat(), 7, 3000),
              Occasion(3, "anniversary", day(25).isoformat()[5:], 14)]
    ideas = [Idea(1, 1, "Ceramic pour-over", occasion="birthday", status="given"),
             Idea(2, 1, "Pocket sketchbook", 1495, "Art shop", "Fits her day pack", "A6", "birthday"),
             Idea(3, 2, "Linen tea towels", 3000, occasion="housewarming", status="bought",
                  bought_on=day(-2), paid_cents=3250, hiding="Hall closet")]
    return Database({person.id: person for person in people}, {event.key: event for event in events},
                    {idea.id: idea for idea in ideas}, {1: Gift(1, day(-360), "birthday", 2800)}, 4, 4)


def _person_change(database, args):
    names = ("name", "relationship", "notes", "birthday", "budget_cents", "birthday_lead", "birthday_budget_cents")
    changes = {name: getattr(args, name) for name in names if hasattr(args, name)}
    if args.command == "add":
        person = Person(database.next_person_id, args.person, **changes)
        database.next_person_id += 1
        action = "added"
    else:
        person = database.person(args.person)
        if args.command == "remove":
            database.remove(person.id)
            return {"action": "removed", "person": record(person)}
        if args.command == "edit":
            if not changes:
                raise ValueError("edit requires at least one change")
            if changes.get("birthday") == "":
                changes.setdefault("birthday_lead", 14)
                changes.setdefault("birthday_budget_cents", None)
            person = replace(person, **changes)
            action = "edited"
        else:
            person = replace(person, archived=args.command == "archive")
            action = args.command + "d"
    database.people[person.id] = person
    return {"action": action, "person": record(person)}


def _occasion_change(database, args):
    person = database.person(args.person)
    key = person.id, args.label.casefold()
    if key[1] == "birthday":
        raise ValueError("birthday is reserved; use edit NAME --birthday instead")
    if args.command == "remove-occasion":
        if key not in database.occasions:
            raise ValueError(f"unknown occasion {args.label!r} for {person.name}")
        event = database.occasions.pop(key)
        action = "removed"
    else:
        if key in database.occasions and not args.replace:
            raise ValueError(f"duplicate occasion {args.label!r} for {person.name}; use --replace")
        event = Occasion(person.id, args.label, args.when, args.lead, args.budget)
        database.occasions[key] = event
        action = "scheduled"
    return {"action": action, "name": person.name, "occasion": record(event)}


def _idea_change(database, args):
    gift = None
    if args.command == "idea":
        person = database.person(args.person)
        idea = Idea(database.next_idea_id, person.id, args.title, args.price, args.source, args.why,
                    args.detail, args.occasion or "")
        database.next_idea_id += 1
        warn = True
    else:
        old = database.idea(args.id)
        person = database.people[old.person_id]
        idea, gift = old.advance(args.status, args.today, price=args.price, hiding=args.hide,
                                 occasion=args.occasion, when=args.date)
        warn = args.status in ("shortlisted", "bought") or (args.status == "wrapped" and not old.bought_on)
    database.ideas[idea.id] = idea
    result = {"idea": record(idea), "name": person.name, "warnings": database.warnings(idea) if warn else []}
    if gift:
        database.history[idea.id] = gift
        result["gift"] = record(gift)
    return result


def run(args) -> dict:
    command, today = args.command, args.today
    path = args.path if command == "sample" and args.path else args.db
    database = load_database(path, today)
    as_of = {"as_of": today.isoformat()}
    if command == "list":
        return {**as_of, "people": reports.listing(database, today, args.all)}
    if command == "show":
        return {**as_of, **reports.show(database, database.person(args.person), today)}
    if command == "upcoming":
        return {**as_of, "occasions": reports.upcoming(database, today, args.days, args.all)}
    if command == "stats":
        return {**as_of, **reports.stats(database, today, args.all)}
    if command == "search":
        return {**as_of, **reports.search(database, args.query)}
    if command in ("history", "ideas"):
        person = database.person(args.person) if args.person else None
        if command == "history":
            return {**as_of, "history": reports.history(database, person)}
        return {**as_of, "ideas": reports.ideas(database, person, args.status, args.occasion, args.max_price)}
    if command == "export":
        export_csv(args.path, database, path, args.force)
        return {"exported": len(database.people)}
    if command == "import":
        merged = import_csv(args.path, database, today)
        result = {"imported": len(merged.people) - len(database.people)}
        database = merged
    elif command == "sample":
        if database.people and not args.force:
            raise ValueError("refusing to replace a non-empty database; use --force")
        database = sample_database(today)
        result = {"sampled": len(database.people)}
    elif command in ("add", "edit", "archive", "unarchive", "remove"):
        result = _person_change(database, args)
    elif command in ("occasion", "remove-occasion"):
        result = _occasion_change(database, args)
    else:
        result = _idea_change(database, args)
    write_database(path, database, today)
    return result


def _table(header, rows):
    if not rows:
        print("No matching records.")
        return
    lines = [header, *[[str(value) for value in row] for row in rows]]
    widths = [max(map(len, column)) for column in zip(*lines)]
    for line in lines:
        print("  ".join(cell.ljust(width) for cell, width in zip(line, widths)).rstrip())


def _ideas(rows):
    _table(["ID", "PERSON", "STATUS", "PRICE", "OCCASION", "TITLE"], [
        [row["id"], row["name"], row["status"], money(row["price_cents"]), row["occasion"] or "-", row["title"]]
        for row in rows
    ])


def _history(rows):
    _table(["DATE", "ID", "PERSON", "OCCASION", "PRICE", "TITLE"], [
        [row["given_on"], row["idea_id"], row["name"], row["occasion"], money(row["actual_cents"]), row["title"]]
        for row in rows
    ])


def _show(result):
    person = result["person"]
    state = "archived" if person["archived"] else "active"
    print(f"{person['name']} ({state})  Relationship: {person['relationship'] or '-'}")
    print(f"Birthday: {person['birthday'] or '-'}  Budget: {money(person['budget_cents'])}  "
          f"Spent: {money(result['spent_cents'])}")
    print(f"Notes: {person['notes'] or '-'}")
    print("Occasions:")
    _table(["OCCASION", "WHEN", "NEXT", "LEAD", "OVERRIDE"], [
        [row["label"], row["when"], row["next_date"] or "-", f"{row['lead']}d", money(row["budget_cents"])]
        for row in result["occasions"]
    ])
    print("Ideas by status:")
    for status, rows in result["ideas"].items():
        print(f"{status} ({len(rows)})")
        for row in rows:
            print(f"  #{row['id']} {row['title']}  {money(row['price_cents'])}  {row['occasion'] or '-'}")
            for key in ("source", "why", "detail", "hiding"):
                if row[key]:
                    print(f"    {key}: {row[key]}")
    print("Given history:")
    _history(result["history"])


def _upcoming(events):
    rows = []
    for event in events:
        flags = [text for field, text in (("overdue_to_buy", "BUY OVERDUE"), ("no_ideas", "NO IDEAS"),
                                          ("purchased", "BOUGHT"), ("given", "GIVEN"),
                                          ("over_budget", "OVER BUDGET")) if event[field]]
        label = event["occasion"] + (f" ({event['age']})" if event["age"] is not None else "")
        rows.append([event["date"], f"{event['days_left']}d", event["name"], label, event["buy_by"],
                     money(event["budget_cents"]), money(event["spent_cents"]), event["live_ideas"],
                     ", ".join(flags) or "-"])
    _table(["DATE", "IN", "PERSON", "OCCASION", "BUY BY", "BUDGET", "SPENT", "IDEAS", "FLAGS"], rows)


def _stats(result):
    print(f"As of {result['as_of']}")
    print("Ideas: " + ", ".join(f"{key} {count}" for key, count in result["ideas_by_status"].items()))
    print(f"Spent: {money(result['spent_cents'])}  This year: {money(result['spent_this_year_cents'])}  "
          f"Average given: {money(result['average_gift_cents'])}")
    for label, key in (("PERSON", "by_person_cents"), ("OCCASION", "by_occasion_cents")):
        _table([label, "SPENT"], [[name, money(amount)] for name, amount in result[key].items()])
    print(f"Occasions: {result['occasions_30d']} in 30 days, {result['occasions_90d']} in 90 days")
    print("No live ideas: " + (", ".join(result["people_without_ideas"]) or "-"))
    for row in result["over_budget"]:
        print(f"OVER BUDGET: {row['name']} / {row['occasion']} / {row['title']}: "
              f"{money(row['price_cents'])} vs {money(row['budget_cents'])}")


def display(command, result):
    if command == "list":
        _table(["PERSON", "STATUS", "NEXT", "OCCASION", "IDEAS"], [
            [row["name"], "archived" if row["archived"] else "active", row["next_date"] or "-",
             row["next_occasion"] or "-", row["live_ideas"]] for row in result["people"]
        ])
    elif command == "show":
        _show(result)
    elif command == "history":
        _history(result["history"])
    elif command == "upcoming":
        _upcoming(result["occasions"])
    elif command == "stats":
        _stats(result)
    elif command in ("ideas", "search"):
        if command == "search":
            print("People: " + (", ".join(row["name"] for row in result["people"]) or "-"))
        _ideas(result["ideas"])
    elif "idea" in result:
        idea = result["idea"]
        print(f"idea {idea['id']} for {result['name']}: {idea['title']} ({idea['status']})")
        for warning in result["warnings"]:
            print(f"WARNING: {warning}")
    elif "person" in result:
        print(f"{result['action']} person {result['person']['id']}: {result['person']['name']}")
    elif "occasion" in result:
        print(f"{result['action']} {result['occasion']['label']} for {result['name']}")
    else:
        action, count = next(iter(result.items()))
        print(f"{action} {count} {'person' if count == 1 else 'people'}")


def main(argv=None):
    defaults = argparse.Namespace(db=Path("giftstash.json"), today=date.today(), json=False)
    args = build_parser().parse_args(argv, namespace=defaults)
    try:
        result = run(args)
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            display(args.command, result)
        return 0
    except (OSError, ValueError, csv.Error, OverflowError) as error:
        print(f"giftstash: {error}", file=sys.stderr)
        return 1
