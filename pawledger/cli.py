"""Command-line interface for PawLedger."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

from .display import display
from .models import (DOSE_STATUSES, SCHEDULES, VISIT_STATUSES, Medication, Pet, Task, Visit, Weight,
                     clock, decimal, number, parse_date, positive_int, quantity, record, weekdays)
from .reports import Reports, medication_row, weight_trend
from .storage import Database, DoubleDoseError, export_csv, import_csv, load_database, write_database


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


def _times(value):
    return ",".join(clock(part) for part in value.split(","))


def _optional_date(value):
    return parse_date(value) if value else None


def build_parser():
    common = argparse.ArgumentParser(add_help=False, argument_default=argparse.SUPPRESS)
    common.add_argument("--db", type=Path, metavar="PATH", help="JSON database (default: ./pawledger.json)")
    common.add_argument("--today", type=_argument(parse_date), metavar="YYYY-MM-DD", help="override the local date")
    common.add_argument("--json", action="store_true", help="print machine-readable JSON")
    parser = argparse.ArgumentParser(prog="pawledger", description="Track pet care and medication doses offline.",
                                     parents=[common], allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)

    def command(name, description, aliases=()):
        child = commands.add_parser(name, help=description, description=description, parents=[common],
                                    aliases=aliases, allow_abbrev=False)
        child.set_defaults(command=name)
        return child

    def named(name, description, subject=None):
        child = command(name, description)
        child.add_argument("pet", type=_argument(_label), metavar="PET", help="pet name (case-insensitive)")
        if subject:
            child.add_argument(subject, type=_argument(_label), metavar=subject.upper())
        return child

    def recurrence(child, required):
        rule = child.add_mutually_exclusive_group(required=required)
        rule.add_argument("--interval", type=_argument(positive_int), metavar="DAYS")
        rule.add_argument("--weekdays", type=_argument(weekdays), metavar="MON,WED,...")
        child.add_argument("--start", type=_argument(parse_date), help="first eligible date (default: today)")
        return rule

    add = named("add", "add a pet")
    add.add_argument("--weight", type=_argument(quantity), metavar="KG", help="log a baseline weight today")
    edit = named("edit", "change pet fields; use '' to clear an optional field")
    edit.add_argument("--name", type=_argument(_label), default=argparse.SUPPRESS)
    for child in (add, edit):
        for field in ("species", "breed", "sex", "microchip", "vet", "phone"):
            child.add_argument(f"--{field}", type=str.strip, default=argparse.SUPPRESS)
        child.add_argument("--birthdate", type=_argument(_optional_date), default=argparse.SUPPRESS)
        child.add_argument("--notes", default=argparse.SUPPRESS)
        child.add_argument("--allergies", default=argparse.SUPPRESS)
    named("archive", "hide a pet from active views without deleting records")
    named("unarchive", "restore a pet to active views")
    remove = named("remove", "permanently delete a pet and ALL its schedules, visits and history")
    remove.add_argument("--yes", action="store_true", required=True, help="confirm permanent deletion")

    med = named("med", "add a medication (daily unless a different rule is supplied)", "medication")
    med.add_argument("--dose", type=_argument(quantity), required=True, help="amount per administration")
    med.add_argument("--unit", type=_argument(_label), required=True, help="tablet, ml, mg, drops or custom unit")
    med.add_argument("--schedule", choices=SCHEDULES)
    recurrence(med, False).add_argument("--day", type=_argument(positive_int), help="day of month (1-31)")
    med.add_argument("--times-per-day", type=_argument(positive_int), metavar="N", help="1-6 numbered slots")
    med.add_argument("--times", type=_argument(_times), metavar="HH:MM,...", help="in increasing order")
    course = med.add_mutually_exclusive_group()
    course.add_argument("--end", type=_argument(parse_date), help="last eligible day (inclusive)")
    course.add_argument("--course", type=_argument(positive_int), metavar="DAYS", help="calendar days including start")
    med.add_argument("--instructions", default="")
    med.add_argument("--supply", type=_argument(quantity), help="stock in the same unit as --dose")
    med.add_argument("--threshold", "--refill-threshold", type=_argument(quantity),
                     help="refill at or below this amount")
    named("disable", "pause a medication from today", "medication")
    named("enable", "resume a medication from today without changing its anchor", "medication")
    refill = named("refill", "add to tracked supply", "medication")
    refill.add_argument("amount", type=_argument(quantity))

    dose = named("dose", "log an administration or a skipped slot", "medication")
    dose.add_argument("--slot", type=_argument(positive_int), help="1-based; required for multiple slots")
    dose.add_argument("--status", choices=DOSE_STATUSES, default="given")
    dose.add_argument("--time", type=_argument(clock), metavar="HH:MM")
    dose.add_argument("--reason", default="", help="required for skipped doses")
    dose.add_argument("--force", action="store_true", help="acknowledge a potential double dose")
    undo = command("undo-dose", "delete a dose entry and restore the amount actually debited")
    undo.add_argument("id", type=_argument(positive_int), metavar="ID")
    recurrence(named("task", "schedule a recurring chore, e.g. feeding, nails or grooming", "task"), True)
    snooze = named("snooze", "defer a task from today or its next due date, whichever is later", "task")
    snooze.add_argument("--days", type=_argument(positive_int), required=True)
    done = named("done", "record a completed care task", "task")
    weight = named("weight", "record a weight in kilograms")
    weight.add_argument("kg", type=_argument(quantity), metavar="KG")
    for child in (dose, done, weight):
        child.add_argument("--date", type=_argument(parse_date), help="default: today")
        child.add_argument("--note", default="")
    for child in (dose, done):
        child.add_argument("--who", type=_argument(_label), default=argparse.SUPPRESS)

    visit = named("visit", "record a vet visit or book an appointment")
    visit.add_argument("date", type=_argument(parse_date), metavar="YYYY-MM-DD")
    visit.add_argument("--reason", required=True)
    visit.add_argument("--time", type=_argument(clock), metavar="HH:MM")
    visit.add_argument("--clinic", type=str.strip, default="")
    visit.add_argument("--cost", type=_argument(lambda value: quantity(value, 2)))
    visit.add_argument("--notes", default="")
    visit.add_argument("--follow-up", type=_argument(parse_date))
    visit.add_argument("--status", choices=VISIT_STATUSES, help="default: done if past, otherwise scheduled")
    status = command("visit-status", "mark a visit done, cancelled or scheduled")
    status.add_argument("id", type=_argument(positive_int), metavar="ID")
    status.add_argument("status", choices=VISIT_STATUSES)
    status.add_argument("--follow-up", type=_argument(_optional_date), default=argparse.SUPPRESS,
                        help="change the follow-up date or use '' to clear")

    listing = command("list", "list pets and their next dose, task and appointment", ("pets",))
    show = named("show", "show a pet's details, care, visits, recent doses and weight trend")
    show.add_argument("--limit", type=_argument(positive_int), default=10, help="recent doses (default: 10)")
    named("weights", "show weight history and change in kilograms")
    meds = command("meds", "show medication schedules and supply")
    meds.add_argument("pet", nargs="?", type=_argument(_label), metavar="PET")
    agenda = command("agenda", "show due doses, chores, appointments, follow-ups and refill alerts")
    agenda.add_argument("--days", type=_argument(number), default=0, help="days after today to include (default: 0)")
    stats = command("stats", "summarize household activity and upcoming care")
    adherence = command("adherence", "compare scheduled slots with logged doses")
    history = command("history", "show dose and care logs, newest first, including archives")
    history.add_argument("--status", choices=(*DOSE_STATUSES, "done"))
    history.add_argument("--limit", type=_argument(positive_int))
    for child in (history, adherence):
        child.add_argument("--pet", type=_argument(_label))
        child.add_argument("--med", "--medication", dest="medication", type=_argument(_label))
        child.add_argument("--to", dest="end", type=_argument(parse_date), metavar="DATE")
    history.add_argument("--from", dest="start", type=_argument(parse_date), metavar="DATE")
    window = adherence.add_mutually_exclusive_group()
    window.add_argument("--from", dest="start", type=_argument(parse_date), metavar="DATE")
    window.add_argument("--days", type=_argument(positive_int), default=30, help="days ending at --to (default: 30)")
    for child in (listing, meds, agenda, stats, adherence):
        child.add_argument("--all", action="store_true", help="include archived pets")
    search = command("search", "search pets, schedules, visits and log notes, including archives")
    search.add_argument("query", type=_argument(_label))
    sample = command("sample", "create an example household relative to today")
    sample.add_argument("path", nargs="?", type=Path, help="destination instead of --db")
    sample.add_argument("--force", action="store_true", help="replace a non-empty valid database")
    export = command("export", "export the whole household to CSV", ("export-csv",))
    export.add_argument("--force", action="store_true", help="replace an existing export")
    load = command("import", "append a complete CSV collection without renumbering", ("import-csv",))
    for child in (export, load):
        child.add_argument("path", type=Path, metavar="PATH")
    return parser


def sample_database(today: date) -> Database:
    def day(offset):
        return today + timedelta(days=offset)

    db = Database()
    dog = db.add(Pet, "Maple", "dog", "Terrier mix", day(-1700), "female", vet="Dr. Lee", phone="555-0142")
    cat = db.add(Pet, "Fig", "cat", "Domestic shorthair", day(-940), "male", notes="Bring the blue carrier.")
    daily = db.add(Medication, dog.id, "Joint chew", 500, "tablet", day(-1), times="08:00",
                   instructions="With breakfast", supply_milli=2000, threshold_milli=1000)
    previous_month = today.replace(day=1) - timedelta(days=1)
    previous = previous_month.replace(day=min(previous_month.day, today.day))
    preventive = db.add(Medication, cat.id, "Flea preventive", 1000, "tube", previous, schedule="monthly",
                        day=today.day, supply_milli=4000, threshold_milli=1000)
    db.log_dose(daily, day(-1), today, 1, "given", "07:58", "Sam")
    db.log_dose(preventive, previous, today, 1, "given", who="Jo", note="Applied after brushing")
    nails = db.add(Task, dog.id, "Nails", day(-16), interval=14)
    db.complete(nails, day(-16), today, "Jo", "Used the clippers")
    db.add(Task, cat.id, "Litter", today, interval=1)
    db.add(Visit, cat.id, day(2), "Annual exam", "14:30", "Oak Vet")
    db.add(Weight, dog.id, day(-35), "8.5")
    db.add(Weight, dog.id, today, "8.7")
    db.add(Weight, cat.id, today, "4.6")
    return db


def _pet_change(db, args):
    names = ("name", "species", "breed", "birthdate", "sex", "microchip", "vet", "phone", "notes", "allergies")
    changes = {name: getattr(args, name) for name in names if hasattr(args, name)}
    if args.command == "add":
        pet = db.add(Pet, args.pet, **changes)
        if args.weight is not None:
            db.add(Weight, pet.id, args.today, decimal(args.weight))
        action = "added"
    else:
        pet = db.pet(args.pet)
        if args.command == "remove":
            db.remove(pet.id)
            return {"message": f"removed {pet.name} and all associated records", "pet": record(pet)}
        if args.command in ("archive", "unarchive"):
            changes["archived"] = args.command == "archive"
        if not changes:
            raise ValueError("edit requires at least one change")
        pet = replace(pet, **changes)
        db.pets[pet.id] = pet
        action = {"archive": "archived", "unarchive": "unarchived", "edit": "updated"}[args.command]
    return {"message": f"{action} pet {pet.id}: {pet.name}", "pet": record(pet)}


def _new_med(db, pet, args):
    start = args.start or args.today
    end = start + timedelta(days=args.course - 1) if args.course else args.end
    if args.threshold is not None and args.supply is None:
        raise ValueError("--threshold requires --supply")
    schedule = args.schedule
    if not schedule:
        schedule = "every" if args.interval else "weekdays" if args.weekdays else "monthly" if args.day else "daily"
    slots = args.times_per_day or (len(args.times.split(",")) if args.times else 1)
    return db.add(Medication, pet.id, args.medication, args.dose, args.unit, start, schedule=schedule,
                  interval=args.interval, weekdays=args.weekdays or "", day=args.day, slots=slots,
                  times=args.times or "", end=end, instructions=args.instructions, supply_milli=args.supply,
                  threshold_milli=args.threshold or 0)


def _med_change(db, args):
    command, today = args.command, args.today
    if command == "undo-dose":
        entry = db.undo_dose(args.id)
        med = db.medications[entry.medication_id]
        return {"message": f"removed dose {entry.id}; restored {decimal(entry.debited_milli)} {med.unit}",
                "dose": record(entry), "medication": medication_row(med, today)}
    pet = db.pet(args.pet)
    if command == "med":
        med = _new_med(db, pet, args)
        action = "added"
    else:
        med = db.medication(pet.id, args.medication)
        if command == "dose":
            if med.slots > 1 and args.slot is None:
                raise ValueError(f"--slot is required for {med.name} (1-{med.slots})")
            entry, warnings = db.log_dose(med, args.date or today, today, args.slot or 1, args.status,
                                          args.time or "", getattr(args, "who", ""), args.note, args.reason, args.force)
            med = db.medications[med.id]
            message = f"dose {entry.id}: {pet.name} / {med.name} {entry.date} slot {entry.slot} {entry.status}"
            if med.supply_milli is not None:
                message += f"; {decimal(med.supply_milli)} {med.unit} left"
            return {"message": message, "dose": record(entry), "medication": medication_row(med, today),
                    "warnings": warnings}
        if command == "refill":
            if med.supply_milli is None or not args.amount:
                raise ValueError("refill requires tracked supply and a positive amount")
            med = replace(med, supply_milli=med.supply_milli + args.amount)
            action = "refilled"
        else:
            med = med.toggle(command == "enable", today)
            action = command + "d"
        db.medications[med.id] = med
    message = f"{action} medication {med.id} for {pet.name}: {med.name}"
    if command == "refill":
        message += f"; {decimal(med.supply_milli)} {med.unit} left"
    return {"message": message, "medication": medication_row(med, today)}


def _task_change(db, args):
    pet = db.pet(args.pet)
    if args.command == "task":
        task = db.add(Task, pet.id, args.task, args.start or args.today, args.interval, args.weekdays or "")
        action = "added"
    else:
        task = db.task(pet.id, args.task)
        if args.command == "done":
            entry = db.complete(task, args.date or args.today, args.today, getattr(args, "who", ""), args.note)
            return {"message": f"completed {pet.name} / {task.name} on {entry.date}", "completion": record(entry)}
        task = db.snooze(task, args.today, args.days)
        action = "snoozed"
    due = task.due(db.last_done().get(task.id))
    return {"message": f"{action} task {task.id} for {pet.name}: {task.name}; due {due}",
            "task": {**record(task), "due": str(due)}}


def _visit_change(db, args):
    if args.command == "visit":
        pet = db.pet(args.pet)
        status = args.status or ("done" if args.date < args.today else "scheduled")
        visit = db.add(Visit, pet.id, args.date, args.reason, args.time or "", args.clinic,
                       args.cost, args.notes, args.follow_up, status)
    else:
        if args.id not in db.visits:
            raise ValueError(f"unknown visit id {args.id}")
        previous = db.visits[args.id]
        visit = replace(previous, status=args.status, follow_up=getattr(args, "follow_up", previous.follow_up))
        db.visits[visit.id] = visit
        pet = db.pets[visit.pet_id]
    return {"message": f"visit {visit.id} for {pet.name}: {visit.date} {visit.status}", "visit": record(visit)}


def _read(db, args):
    command, today = args.command, args.today
    include_archived = getattr(args, "all", False) or command in ("show", "history", "weights", "search")
    views = Reports(db, today, include_archived)
    pet = db.pet(args.pet) if getattr(args, "pet", None) else None
    if command == "list":
        return {"pets": views.listing()}
    if command == "meds":
        return {"medications": views.meds(pet)}
    if command == "agenda":
        if args.days > 3660:
            raise ValueError("agenda supports up to 3660 days ahead")
        return views.agenda(args.days)
    if command == "stats":
        return views.stats()
    if command == "history":
        return {"history": views.history(pet, args.medication, args.start, args.end, args.status, args.limit)}
    if command == "show":
        return views.show(pet, args.limit)
    if command == "weights":
        return weight_trend(db, pet, today)
    if command == "search":
        return {"matches": views.search(args.query)}
    end = args.end or today
    start = args.start or date.fromordinal(max(1, end.toordinal() - args.days + 1))
    if (end - start).days >= 36600:
        raise ValueError("adherence supports up to 36600 days")
    return views.adherence(start, end, pet, args.medication)


def _pet_count(action, count):
    noun = "pet" if count == 1 else "pets"
    return {"message": f"{action} {count} {noun}", action: count}


def run(args):
    command, today = args.command, args.today
    path = args.path if command == "sample" and args.path else args.db
    db = load_database(path, today)
    if command in ("list", "show", "weights", "meds", "agenda", "stats", "history", "adherence", "search"):
        return {"as_of": str(today), **_read(db, args)}
    if command == "export":
        export_csv(args.path, db, path, args.force)
        return _pet_count("exported", len(db.pets))
    if command == "import":
        old_count = len(db.pets)
        db = import_csv(args.path, db, today)
        result = _pet_count("imported", len(db.pets) - old_count)
    elif command == "sample":
        if db.pets and not args.force:
            raise ValueError("refusing to replace a non-empty database; use --force")
        db = sample_database(today)
        result = _pet_count("sampled", len(db.pets))
    elif command in ("add", "edit", "archive", "unarchive", "remove"):
        result = _pet_change(db, args)
    elif command in ("med", "enable", "disable", "dose", "undo-dose", "refill"):
        result = _med_change(db, args)
    elif command in ("task", "done", "snooze"):
        result = _task_change(db, args)
    elif command == "weight":
        pet = db.pet(args.pet)
        entry = db.add(Weight, pet.id, args.date or today, decimal(args.kg), args.note)
        result = {"message": f"weight {entry.id} for {pet.name}: {entry.kg} kg on {entry.date}",
                  "weight": record(entry)}
    else:
        result = _visit_change(db, args)
    write_database(path, db, today)
    return result


def main(argv=None):
    defaults = argparse.Namespace(db=Path("pawledger.json"), today=date.today(), json=False)
    args = build_parser().parse_args(argv, namespace=defaults)
    try:
        result = run(args)
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            display(args.command, result)
        return 0
    except (OSError, ValueError, csv.Error, OverflowError) as error:
        if args.json and isinstance(error, DoubleDoseError):
            print(json.dumps({"error": "double dose", "warnings": [str(error)]}, ensure_ascii=False))
        print(f"pawledger: {error}", file=sys.stderr)
        return 1
