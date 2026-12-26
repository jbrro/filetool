"""Validated storage and subscription calculations for subwatch."""

from __future__ import annotations

import calendar
import csv
import io
import json
import os
import re
import tempfile
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
from pathlib import Path


VERSION = 1
CYCLES = ("weekly", "monthly", "quarterly", "yearly")
CSV_FIELDS = (
    "id",
    "name",
    "price",
    "currency",
    "cycle",
    "next",
    "trial_end",
    "cancel_url",
    "note",
    "remind_days",
    "cancelled_date",
    "anchor_day",
)
_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")


class DatabaseError(ValueError):
    """Raised when the JSON database cannot be safely loaded or validated."""


def new_database():
    return {"version": VERSION, "subscriptions": []}


def parse_date(value, label="date"):
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if not isinstance(value, str):
        raise ValueError(f"{label} must be YYYY-MM-DD")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as error:
        raise ValueError(f"{label} must be a valid YYYY-MM-DD date") from error
    if parsed.isoformat() != value:
        raise ValueError(f"{label} must be YYYY-MM-DD")
    return parsed


def parse_amount(value, label="price"):
    if isinstance(value, bool):
        raise ValueError(f"{label} must be a finite non-negative amount")
    try:
        amount = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError) as error:
        raise ValueError(f"{label} must be a finite non-negative amount") from error
    if not amount.is_finite() or amount < 0:
        raise ValueError(f"{label} must be a finite non-negative amount")
    return amount


def amount_text(value):
    return format(parse_amount(value), "f")


def normalize_currency(value):
    if not isinstance(value, str):
        raise ValueError("currency must be exactly three letters")
    currency = value.upper()
    if not _CURRENCY_RE.fullmatch(currency):
        raise ValueError("currency must be exactly three letters")
    return currency


def normalize_name(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("name must not be empty")
    return value.strip()


def name_key(value):
    return normalize_name(value).casefold()


def parse_nonnegative_int(value, label):
    if isinstance(value, bool):
        raise ValueError(f"{label} must be a non-negative integer")
    if isinstance(value, int):
        parsed = value
    elif isinstance(value, str) and value.strip().isdecimal():
        parsed = int(value.strip())
    else:
        raise ValueError(f"{label} must be a non-negative integer")
    if parsed < 0:
        raise ValueError(f"{label} must be a non-negative integer")
    return parsed


def _optional_text(value, label):
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise ValueError(f"{label} must be text")
    return value


def validate_record(record, index=None):
    prefix = f"subscription {index}: " if index is not None else "subscription: "
    if not isinstance(record, dict):
        raise DatabaseError(prefix + "must be an object")
    required = ("id", "name", "price", "currency", "cycle", "next", "anchor_day")
    missing = [key for key in required if key not in record]
    if missing:
        raise DatabaseError(prefix + "missing " + ", ".join(missing))
    if not isinstance(record["id"], str) or not record["id"].strip():
        raise DatabaseError(prefix + "id must be non-empty text")
    try:
        name = normalize_name(record["name"])
        price = parse_amount(record["price"])
        currency = normalize_currency(record["currency"])
        cycle = record["cycle"]
        next_date = parse_date(record["next"], "next")
        anchor_day = int(record["anchor_day"])
    except (ValueError, TypeError, OverflowError) as error:
        raise DatabaseError(prefix + str(error)) from error
    if cycle not in CYCLES:
        raise DatabaseError(prefix + f"cycle must be one of {', '.join(CYCLES)}")
    if not 1 <= anchor_day <= 31:
        raise DatabaseError(prefix + "anchor_day must be between 1 and 31")
    if "trial_end" in record and record["trial_end"] is not None:
        try:
            parse_date(record["trial_end"], "trial-end")
        except ValueError as error:
            raise DatabaseError(prefix + str(error)) from error
    for field in ("cancel_url", "note"):
        if field in record and record[field] is not None and not isinstance(record[field], str):
            raise DatabaseError(prefix + f"{field} must be text")
    if "remind_days" in record and record["remind_days"] is not None:
        try:
            parse_nonnegative_int(record["remind_days"], "remind-days")
        except ValueError as error:
            raise DatabaseError(prefix + str(error)) from error
    if "cancelled_date" in record and record["cancelled_date"] is not None:
        try:
            parse_date(record["cancelled_date"], "cancelled-date")
        except ValueError as error:
            raise DatabaseError(prefix + str(error)) from error
    return {
        "id": record["id"].strip(),
        "name": name,
        "price": amount_text(price),
        "currency": currency,
        "cycle": cycle,
        "next": next_date.isoformat(),
        "trial_end": (
            None if record.get("trial_end") is None
            else parse_date(record["trial_end"], "trial-end").isoformat()
        ),
        "cancel_url": record.get("cancel_url"),
        "note": record.get("note"),
        "remind_days": (
            None
            if record.get("remind_days") is None
            else parse_nonnegative_int(record["remind_days"], "remind-days")
        ),
        "cancelled_date": (
            None if record.get("cancelled_date") is None
            else parse_date(record["cancelled_date"], "cancelled-date").isoformat()
        ),
        "anchor_day": anchor_day,
    }


def validate_database(database):
    if not isinstance(database, dict):
        raise DatabaseError("database root must be an object")
    if database.get("version") != VERSION:
        raise DatabaseError(f"database version must be {VERSION}")
    subscriptions = database.get("subscriptions")
    if not isinstance(subscriptions, list):
        raise DatabaseError("database subscriptions must be a list")
    normalized = []
    active_names = set()
    ids = set()
    for index, record in enumerate(subscriptions, 1):
        clean = validate_record(record, index)
        if clean["id"] in ids:
            raise DatabaseError(f"subscription {index}: duplicate id {clean['id']!r}")
        ids.add(clean["id"])
        if clean["cancelled_date"] is None:
            key = name_key(clean["name"])
            if key in active_names:
                raise DatabaseError(f"duplicate active subscription name {clean['name']!r}")
            active_names.add(key)
        normalized.append(clean)
    return {"version": VERSION, "subscriptions": normalized}


def load_database(path):
    path = Path(path)
    if not path.exists():
        return new_database()
    try:
        with path.open("r", encoding="utf-8") as handle:
            raw = json.load(handle)
    except json.JSONDecodeError as error:
        raise DatabaseError(f"database {path} is not valid JSON: {error.msg}") from error
    except UnicodeDecodeError as error:
        raise DatabaseError(f"database {path} is not valid UTF-8") from error
    return validate_database(raw)


def write_database(path, database):
    path = Path(path)
    clean = validate_database(database)
    parent = path.parent if path.parent != Path("") else Path(".")
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=parent, prefix=f".{path.name}.", suffix=".tmp", delete=False
        ) as handle:
            temporary = Path(handle.name)
            json.dump(clean, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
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


def _active(database):
    return [record for record in database["subscriptions"] if record["cancelled_date"] is None]


def _matching(database, name, active_only=False):
    key = name_key(name)
    records = [record for record in database["subscriptions"] if name_key(record["name"]) == key]
    if active_only:
        records = [record for record in records if record["cancelled_date"] is None]
    return records


def find_unique(database, name, active_only=False):
    records = _matching(database, name, active_only=active_only)
    if not records:
        kind = "active subscription" if active_only else "subscription"
        raise ValueError(f"unknown {kind} {name!r}")
    if len(records) > 1:
        raise ValueError(f"multiple subscriptions match {name!r}")
    return records[0]


def add_subscription(database, name, price, cycle, next_date, currency="USD", trial_end=None,
                     cancel_url=None, note=None, remind_days=None):
    name = normalize_name(name)
    if cycle not in CYCLES:
        raise ValueError(f"cycle must be one of {', '.join(CYCLES)}")
    next_date = parse_date(next_date, "next")
    if trial_end is not None:
        trial_end = parse_date(trial_end, "trial-end")
    if any(name_key(record["name"]) == name.casefold() for record in _active(database)):
        raise ValueError(f"duplicate active subscription name {name!r}")
    if cancel_url is not None and not isinstance(cancel_url, str):
        raise ValueError("cancel-url must be text")
    if note is not None and not isinstance(note, str):
        raise ValueError("note must be text")
    if remind_days is not None:
        remind_days = parse_nonnegative_int(remind_days, "remind-days")
    record = {
        "id": uuid.uuid4().hex,
        "name": name,
        "price": amount_text(price),
        "currency": normalize_currency(currency),
        "cycle": cycle,
        "next": next_date.isoformat(),
        "trial_end": None if trial_end is None else trial_end.isoformat(),
        "cancel_url": cancel_url,
        "note": note,
        "remind_days": remind_days,
        "cancelled_date": None,
        "anchor_day": next_date.day,
    }
    database["subscriptions"].append(record)
    return record


def cancel_subscription(database, name, as_of):
    record = find_unique(database, name, active_only=True)
    record["cancelled_date"] = parse_date(as_of, "as-of").isoformat()
    return record


def remove_subscription(database, name):
    record = find_unique(database, name)
    database["subscriptions"].remove(record)
    return record


def advance_date(current, cycle, anchor_day=None):
    current = parse_date(current, "next")
    if cycle == "weekly":
        return current + timedelta(days=7)
    if cycle not in ("monthly", "quarterly", "yearly"):
        raise ValueError(f"cycle must be one of {', '.join(CYCLES)}")
    months = {"monthly": 1, "quarterly": 3, "yearly": 12}[cycle]
    anchor_day = current.day if anchor_day is None else int(anchor_day)
    month_index = current.year * 12 + current.month - 1 + months
    year, month_index = divmod(month_index, 12)
    month = month_index + 1
    day = min(anchor_day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def advance_subscription(database, name):
    record = find_unique(database, name, active_only=True)
    record["next"] = advance_date(record["next"], record["cycle"], record["anchor_day"]).isoformat()
    return record


def due_items(database, as_of, within=7):
    as_of = parse_date(as_of, "as-of")
    within = parse_nonnegative_int(within, "within")
    cutoff = as_of + timedelta(days=within)
    items = []
    for record in _active(database):
        events = []
        renewal = parse_date(record["next"], "next")
        if renewal <= cutoff:
            events.append(_due_event("renewal", renewal, as_of))
        if record["trial_end"] is not None:
            trial_end = parse_date(record["trial_end"], "trial-end")
            if trial_end <= cutoff:
                events.append(_due_event("trial_end", trial_end, as_of))
        if events:
            events.sort(key=lambda event: (event["date"], event["kind"]))
            items.append({
                "id": record["id"],
                "name": record["name"],
                "price": record["price"],
                "currency": record["currency"],
                "cycle": record["cycle"],
                "next": record["next"],
                "trial_end": record["trial_end"],
                "events": events,
                "markers": [event["status"] for event in events],
                "overdue_or_today": any(parse_date(event["date"], "event date") <= as_of for event in events),
            })
    items.sort(key=lambda item: (item["events"][0]["date"], name_key(item["name"])))
    return items


def _due_event(kind, event_date, as_of):
    if event_date < as_of:
        prefix = "OVERDUE "
    elif event_date == as_of:
        prefix = "DUE TODAY "
    else:
        prefix = ""
    label = "RENEWS" if kind == "renewal" else "TRIAL ENDS"
    return {
        "kind": kind,
        "date": event_date.isoformat(),
        "days": (event_date - as_of).days,
        "status": prefix + label,
        "overdue": event_date < as_of,
        "today": event_date == as_of,
    }


def list_items(database, as_of, include_all=False):
    as_of = parse_date(as_of, "as-of")
    records = database["subscriptions"] if include_all else _active(database)
    result = []
    for record in records:
        next_date = parse_date(record["next"], "next")
        trial_end = None if record["trial_end"] is None else parse_date(record["trial_end"], "trial-end")
        result.append({
            "id": record["id"],
            "name": record["name"],
            "price": record["price"],
            "currency": record["currency"],
            "cycle": record["cycle"],
            "next": record["next"],
            "days_left": (next_date - as_of).days,
            "trial_end": record["trial_end"],
            "trial": trial_end is not None and trial_end >= as_of and record["cancelled_date"] is None,
            "cancelled_date": record["cancelled_date"],
            "cancelled": record["cancelled_date"] is not None,
            "note": record["note"],
        })
    result.sort(key=lambda item: (item["next"], name_key(item["name"]), item["id"]))
    return result


def _normalized_costs(record):
    price = parse_amount(record["price"])
    factors = {
        "weekly": (Decimal(52) / Decimal(12), Decimal(52)),
        "monthly": (Decimal(1), Decimal(12)),
        "quarterly": (Decimal(1) / Decimal(3), Decimal(4)),
        "yearly": (Decimal(1) / Decimal(12), Decimal(1)),
    }
    monthly, yearly = factors[record["cycle"]]
    with localcontext() as context:
        context.prec = max(28, len(price.as_tuple().digits) + 12)
        return price * monthly, price * yearly


def money_total_text(value):
    with localcontext() as context:
        context.prec = max(28, len(value.as_tuple().digits) + 12)
        return format(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), "f")


def report_data(database, as_of):
    as_of = parse_date(as_of, "as-of")
    active = _active(database)
    totals = {}
    for record in active:
        monthly, yearly = _normalized_costs(record)
        currency = record["currency"]
        bucket = totals.setdefault(currency, {"monthly": Decimal(0), "yearly": Decimal(0)})
        bucket["monthly"] += monthly
        bucket["yearly"] += yearly
    next_candidates = [record for record in active if parse_date(record["next"], "next") >= as_of]
    next_charge = None
    if next_candidates:
        record = min(next_candidates, key=lambda item: (item["next"], name_key(item["name"])))
        next_charge = {"name": record["name"], "date": record["next"], "currency": record["currency"]}
    return {
        "as_of": as_of.isoformat(),
        "counts": {
            "active": len(active),
            "cancelled": len(database["subscriptions"]) - len(active),
            "trials": sum(
                record["trial_end"] is not None and parse_date(record["trial_end"], "trial-end") >= as_of
                for record in active
            ),
        },
        "totals": {
            currency: {
                "monthly": money_total_text(values["monthly"]),
                "yearly": money_total_text(values["yearly"]),
            }
            for currency, values in sorted(totals.items())
        },
        "next_charge": next_charge,
    }


def export_csv(path, database):
    path = Path(path)
    path.write_text(csv_text(database), encoding="utf-8", newline="")


def csv_text(database):
    handle = io.StringIO(newline="")
    writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
    writer.writeheader()
    for record in database["subscriptions"]:
        writer.writerow({
            "id": record["id"],
            "name": record["name"],
            "price": record["price"],
            "currency": record["currency"],
            "cycle": record["cycle"],
            "next": record["next"],
            "trial_end": record["trial_end"] or "",
            "cancel_url": record["cancel_url"] or "",
            "note": record["note"] or "",
            "remind_days": "" if record["remind_days"] is None else record["remind_days"],
            "cancelled_date": record["cancelled_date"] or "",
            "anchor_day": record["anchor_day"],
        })
    return handle.getvalue()


def _csv_record(row, line_number):
    def required(field):
        value = row.get(field)
        if value is None or not value.strip():
            raise ValueError(f"row {line_number}: {field} is required")
        return value

    raw_id = (row.get("id") or "").strip()
    record = {
        "id": raw_id or uuid.uuid4().hex,
        "name": required("name"),
        "price": required("price"),
        "currency": required("currency"),
        "cycle": required("cycle"),
        "next": required("next"),
        "trial_end": (row.get("trial_end") or "").strip() or None,
        "cancel_url": row.get("cancel_url") or None,
        "note": row.get("note") or None,
        "remind_days": (row.get("remind_days") or "").strip() or None,
        "cancelled_date": (row.get("cancelled_date") or "").strip() or None,
        "anchor_day": (row.get("anchor_day") or "").strip() or None,
    }
    if record["anchor_day"] is None:
        record["anchor_day"] = parse_date(record["next"], "next").day
    try:
        clean = validate_record(record, line_number)
    except DatabaseError as error:
        raise ValueError(str(error)) from error
    return clean


def import_csv(path, database):
    path = Path(path)
    errors = []
    records = []
    try:
        with path.open("r", encoding="utf-8", newline="") as handle:
            reader = csv.DictReader(handle)
            if reader.fieldnames is None:
                raise ValueError("CSV has no header row")
            missing = [field for field in ("name", "price", "currency", "cycle", "next")
                       if field not in reader.fieldnames]
            if missing:
                raise ValueError("CSV is missing required columns: " + ", ".join(missing))
            if None in reader.fieldnames:
                raise ValueError("CSV header contains an empty column name")
            for line_number, row in enumerate(reader, 2):
                if None in row and row[None]:
                    errors.append(f"row {line_number}: too many columns")
                    continue
                try:
                    records.append(_csv_record(row, line_number))
                except ValueError as error:
                    errors.append(str(error))
    except UnicodeDecodeError as error:
        raise ValueError(f"CSV {path} is not valid UTF-8") from error
    except csv.Error as error:
        raise ValueError(f"CSV {path} is invalid: {error}") from error
    if errors:
        raise ValueError("CSV import failed:\n" + "\n".join(errors))
    existing_ids = {record["id"] for record in database["subscriptions"]}
    active_names = {name_key(record["name"]) for record in _active(database)}
    for record in records:
        if record["id"] in existing_ids:
            errors.append(f"row with id {record['id']!r}: duplicate id")
        existing_ids.add(record["id"])
        if record["cancelled_date"] is None:
            key = name_key(record["name"])
            if key in active_names:
                errors.append(f"row with name {record['name']!r}: duplicate active subscription name")
            active_names.add(key)
    if errors:
        raise ValueError("CSV import failed:\n" + "\n".join(errors))
    return {"version": VERSION, "subscriptions": database["subscriptions"] + records}


def ics_escape(value):
    return (str(value).replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
            .replace("\r\n", "\\n").replace("\r", "\\n").replace("\n", "\\n"))


def ics_text(database, default_remind_days=3):
    default_remind_days = parse_nonnegative_int(default_remind_days, "remind-days")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//subwatch//EN", "CALSCALE:GREGORIAN",
             "X-WR-CALNAME:Subwatch"]
    active = sorted(_active(database), key=lambda record: (record["next"], name_key(record["name"])))
    for record in active:
        remind_days = default_remind_days if record["remind_days"] is None else record["remind_days"]
        _append_vevent(lines, record, "renewal", record["next"], remind_days, stamp)
        if record["trial_end"] is not None:
            _append_vevent(lines, record, "trial_end", record["trial_end"], remind_days, stamp)
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


def _append_vevent(lines, record, kind, event_date, remind_days, stamp):
    trial = kind == "trial_end"
    summary = ("Trial ends: " if trial else "Subscription renewal: ") + record["name"]
    description = record["note"] or ("Trial end" if trial else f"{record['price']} {record['currency']} {record['cycle']}")
    uid_suffix = "-trial" if trial else ""
    parsed = parse_date(event_date, "event date")
    lines.extend([
        "BEGIN:VEVENT",
        f"UID:{record['id']}{uid_suffix}@subwatch",
        f"DTSTAMP:{stamp}",
        f"DTSTART;VALUE=DATE:{parsed.strftime('%Y%m%d')}",
        f"DTEND;VALUE=DATE:{(parsed + timedelta(days=1)).strftime('%Y%m%d')}",
        f"SUMMARY:{ics_escape(summary)}",
        f"DESCRIPTION:{ics_escape(description)}",
    ])
    if record["cancel_url"]:
        lines.append(f"URL:{ics_escape(record['cancel_url'])}")
    lines.extend([
        "BEGIN:VALARM",
        "ACTION:DISPLAY",
        f"DESCRIPTION:{ics_escape(summary)}",
        f"TRIGGER:-P{remind_days}D",
        "END:VALARM",
        "END:VEVENT",
    ])
