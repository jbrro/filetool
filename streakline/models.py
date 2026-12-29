"""Habit schedules, dated check-ins and their invariants."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date


DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
SCHEDULES = {"daily": DAYS, "weekdays": DAYS[:5], "weekends": DAYS[5:]}


def parse_date(value: str) -> date:
    if isinstance(value, str):
        try:
            parsed = date.fromisoformat(value)
            if parsed.isoformat() == value:
                return parsed
        except ValueError:
            pass
    raise ValueError("expected a valid YYYY-MM-DD date")


def positive_int(value: str) -> int:
    number = int(value) if re.fullmatch(r"[0-9]+", value) else 0
    if number < 1:
        raise ValueError("expected a positive integer")
    return number


def parse_name(value: str) -> str:
    if not isinstance(value, str) or not value.strip() or not value.strip().isprintable():
        raise ValueError("name must be non-empty, single-line text")
    return value.strip()


def parse_schedule(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("schedule must be text")
    value = value.strip().lower()
    if value in SCHEDULES:
        return value
    parts = [part.strip() for part in value.split(",")]
    if any(part not in DAYS for part in parts) or len(parts) != len(set(parts)):
        raise ValueError("expected daily, weekdays, weekends or distinct days like mon,wed,fri")
    ordered = tuple(day for day in DAYS if day in parts)
    for name, days in SCHEDULES.items():
        if ordered == days:
            return name
    return ",".join(ordered)


def _validate_note(value):
    if not isinstance(value, str) or any(not char.isprintable() and char not in "\r\n\t" for char in value):
        raise ValueError("notes must be text without control characters other than tabs and line breaks")


@dataclass(frozen=True)
class Checkin:
    date: date
    count: int = 1
    note: str = ""
    skipped: bool = False

    def __post_init__(self):
        if type(self.date) is not date or type(self.skipped) is not bool:
            raise ValueError("check-in needs a date and a boolean skipped flag")
        if type(self.count) is not int or self.count < 0 or self.skipped != (self.count == 0):
            raise ValueError("count must be a positive integer for a check or zero for a skip")
        _validate_note(self.note)

    def record(self) -> dict:
        return {"date": self.date.isoformat(), "count": self.count, "note": self.note, "skipped": self.skipped}


@dataclass(frozen=True)
class Habit:
    id: int
    name: str
    started: date
    schedule: str | None = "daily"
    target_per_week: int | None = None
    notes: str = ""
    archived: bool = False
    checkins: tuple[Checkin, ...] = ()

    def __post_init__(self):
        if type(self.id) is not int or self.id < 1:
            raise ValueError("habit id must be a positive integer")
        if parse_name(self.name) != self.name:
            raise ValueError("name must not have surrounding whitespace")
        if type(self.started) is not date or type(self.archived) is not bool:
            raise ValueError("habit needs a start date and a boolean archived flag")
        if self.target_per_week is None:
            if parse_schedule(self.schedule) != self.schedule:
                raise ValueError("expected a canonical schedule")
        elif self.schedule is not None or type(self.target_per_week) is not int or self.target_per_week < 1:
            raise ValueError("a weekly habit needs a positive integer target and no schedule")
        _validate_note(self.notes)
        seen = set()
        for entry in self.checkins:
            if entry.date < self.started:
                raise ValueError(f"{entry.date} is before the start date {self.started}")
            if entry.date in seen:
                raise ValueError(f"already recorded on {entry.date}; uncheck first")
            seen.add(entry.date)

    def log(self, entry: Checkin) -> Habit:
        if self.archived:
            raise ValueError("unarchive the habit before changing its history")
        return replace(self, checkins=(*self.checkins, entry))

    def uncheck(self, when: date) -> Habit:
        if self.archived:
            raise ValueError("unarchive the habit before changing its history")
        remaining = tuple(entry for entry in self.checkins if entry.date != when)
        if len(remaining) == len(self.checkins):
            raise ValueError(f"no check or skip on {when}")
        return replace(self, checkins=remaining)

    def record(self) -> dict:
        return {
            "id": self.id, "name": self.name, "started": self.started.isoformat(),
            "schedule": self.schedule, "target_per_week": self.target_per_week,
            "notes": self.notes, "archived": self.archived,
            "checkins": [entry.record() for entry in sorted(self.checkins, key=lambda entry: entry.date)],
        }


def sample_habits() -> list[Habit]:
    started = date(2026, 12, 21)
    return [
        Habit(1, "Walk", started, "weekdays", notes="After lunch", checkins=(
            Checkin(started), Checkin(date(2026, 12, 22)), Checkin(date(2026, 12, 23), 0, "Rest", True),
            Checkin(date(2026, 12, 24)), Checkin(date(2026, 12, 25)), Checkin(date(2026, 12, 28)),
        )),
        Habit(2, "Read chapters", started, None, 3, checkins=(
            Checkin(started, 2), Checkin(date(2026, 12, 26)), Checkin(date(2026, 12, 29), 2),
        )),
        Habit(3, "Stretch", date(2026, 12, 27), checkins=(
            Checkin(date(2026, 12, 27)), Checkin(date(2026, 12, 29), note="Before breakfast"),
        )),
        Habit(4, "Water plants", started, "sat", archived=True),
    ]
