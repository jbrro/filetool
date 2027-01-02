"""Validated pet-care records, exact quantities and calendar rules."""

from __future__ import annotations

import re
from bisect import bisect_right
from calendar import monthrange
from dataclasses import dataclass, fields, replace
from datetime import date as Date, timedelta
from functools import lru_cache
from typing import get_args, get_type_hints


WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
SCHEDULES = ("daily", "every", "weekdays", "monthly", "as-needed")
DOSE_STATUSES = ("given", "late", "skipped")
VISIT_STATUSES = ("scheduled", "done", "cancelled")


def parse_date(value: str) -> Date:
    if isinstance(value, str):
        try:
            parsed = Date.fromisoformat(value)
            if parsed.isoformat() == value:
                return parsed
        except ValueError:
            pass
    raise ValueError("expected a valid YYYY-MM-DD date")


def clock(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value):
        raise ValueError("expected a valid HH:MM time (24-hour clock)")
    return value


def number(value: str) -> int:
    if not isinstance(value, str) or not value.isascii() or not value.isdecimal():
        raise ValueError("expected a non-negative integer")
    return int(value)


def positive_int(value: str) -> int:
    if not number(value):
        raise ValueError("expected a positive integer")
    return int(value)


def quantity(value: str, places=3) -> int:
    if not isinstance(value, str) or not re.fullmatch(rf"[0-9]+(?:\.[0-9]{{1,{places}}})?", value):
        raise ValueError(f"expected a non-negative amount with up to {places} decimal places")
    whole, _, fraction = value.partition(".")
    return int(whole + fraction.ljust(places, "0"))


def decimal(value: int | None, places=3) -> str | None:
    if value is None:
        return None
    whole, fraction = divmod(abs(value), 10 ** places)
    sign = "-" if value < 0 else ""
    return f"{sign}{whole}.{fraction:0{places}d}".rstrip("0").rstrip(".")


def weekdays(value: str) -> str:
    names = value.lower().split(",")
    if any(name not in WEEKDAYS for name in names) or len(set(names)) != len(names):
        raise ValueError("expected distinct comma-separated weekdays: mon,tue,wed,thu,fri,sat,sun")
    return ",".join(sorted(names, key=WEEKDAYS.index))


def _weekday_offset(day: Date, names: str) -> int:
    return min((WEEKDAYS.index(name) - day.weekday()) % 7 for name in names.split(","))


def _shift(day: Date, days: int) -> Date | None:
    if days <= (Date.max - day).days:
        return day + timedelta(days=days)
    return None


@lru_cache(maxsize=None)
def schema(model):
    result = {}
    for name, hint in get_type_hints(model).items():
        optional = type(None) in get_args(hint)
        result[name] = (get_args(hint)[0] if optional else hint, optional)
    return result


def record(item) -> dict:
    result = {}
    for field in fields(item):
        value = getattr(item, field.name)
        if isinstance(value, Date):
            value = value.isoformat()
        elif isinstance(value, tuple):
            value = [day.isoformat() for day in value]
        result[field.name] = value
    return result


class Record:
    def __post_init__(self):
        for name, (kind, optional) in schema(type(self)).items():
            value = getattr(self, name)
            if value is None and optional:
                continue
            if kind == tuple[Date, ...]:
                if type(value) is not tuple or any(type(day) is not Date for day in value):
                    raise ValueError(f"{name} must be a sequence of dates")
            elif type(value) is not kind:
                raise ValueError(f"{name} must be {kind.__name__}")
            elif kind is int:
                if name in ("supply_milli", "threshold_milli", "debited_milli", "cost_cents"):
                    if value < 0:
                        raise ValueError(f"{name} cannot be negative")
                elif value < 1:
                    raise ValueError(f"{name} must be positive")
                if name == "interval" and value > Date.max.toordinal():
                    raise ValueError("interval is outside the calendar")
            elif kind is str:
                if name in ("notes", "note", "instructions", "allergies", "reason"):
                    if any(not char.isprintable() and char not in "\t\r\n" for char in value):
                        raise ValueError(f"invalid control character in {name}")
                elif not value.isprintable() or value != value.strip():
                    raise ValueError(f"{name} must be trimmed single-line text")
                if name in ("name", "unit") and not value:
                    raise ValueError(f"{name} cannot be empty")
                if name == "time" and value:
                    clock(value)
                if name == "weekdays" and value and weekdays(value) != value:
                    raise ValueError("weekdays must be lowercase in Monday-Sunday order")


@dataclass(frozen=True)
class Pet(Record):
    id: int
    name: str
    species: str = ""
    breed: str = ""
    birthdate: Date | None = None
    sex: str = ""
    microchip: str = ""
    allergies: str = ""
    vet: str = ""
    phone: str = ""
    notes: str = ""
    archived: bool = False

    def age(self, today: Date) -> int | None:
        if self.birthdate is None:
            return None
        birth = self.birthdate
        return today.year - birth.year - ((today.month, today.day) < (birth.month, birth.day))


@dataclass(frozen=True)
class Medication(Record):
    id: int
    pet_id: int
    name: str
    dose_milli: int
    unit: str
    start: Date
    schedule: str = "daily"
    interval: int | None = None
    weekdays: str = ""
    day: int | None = None
    slots: int = 1
    times: str = ""
    end: Date | None = None
    instructions: str = ""
    supply_milli: int | None = None
    threshold_milli: int = 0
    pauses: tuple[Date, ...] = ()

    def __post_init__(self):
        super().__post_init__()
        if self.schedule not in SCHEDULES:
            raise ValueError(f"unknown schedule {self.schedule!r}")
        for schedule, field in (("every", "interval"), ("weekdays", "weekdays"), ("monthly", "day")):
            if (self.schedule == schedule) != bool(getattr(self, field)):
                raise ValueError(f"--{field} is required for {schedule} and invalid for other schedules")
        if self.day and self.day > 31:
            raise ValueError("monthly day must be 1-31")
        if self.end and self.end < self.start:
            raise ValueError("end cannot be before start")
        if self.slots > 6:
            raise ValueError("times per day must be 1-6")
        if self.times:
            times = [clock(value) for value in self.times.split(",")]
            if len(times) != self.slots or times != sorted(set(times)):
                raise ValueError("provide one distinct, increasing clock time per slot")
            if self.schedule == "as-needed":
                raise ValueError("as-needed medication has no clock schedule")
        if self.supply_milli is None and self.threshold_milli:
            raise ValueError("a refill threshold requires supply")
        if tuple(sorted(set(self.pauses))) != self.pauses:
            raise ValueError("pause boundaries must be strictly increasing")

    @property
    def enabled(self) -> bool:
        return len(self.pauses) % 2 == 0

    def toggle(self, enabled: bool, today: Date) -> Medication:
        if self.enabled == enabled:
            return self
        if self.pauses and today == self.pauses[-1]:
            return replace(self, pauses=self.pauses[:-1])
        return replace(self, pauses=(*self.pauses, today))

    def active(self, today: Date) -> bool:
        return self.enabled and self.start <= today <= (self.end or Date.max)

    def slot_time(self, slot: int) -> str:
        if not 1 <= slot <= self.slots:
            raise ValueError(f"slot must be 1-{self.slots} for {self.name}")
        return self.times.split(",")[slot - 1] if self.times else ""

    def _next_scheduled(self, day: Date) -> Date | None:
        if self.schedule == "daily":
            return day
        if self.schedule == "every":
            return _shift(day, (self.start - day).days % self.interval)
        if self.schedule == "weekdays":
            return _shift(day, _weekday_offset(day, self.weekdays))
        if self.schedule == "monthly":
            candidate = day.replace(day=min(self.day, monthrange(day.year, day.month)[1]))
            if candidate >= day:
                return candidate
            following = _shift(day.replace(day=1), monthrange(day.year, day.month)[1])
            if following:
                return following.replace(day=min(self.day, monthrange(following.year, following.month)[1]))
        return None

    def dates(self, start: Date, end: Date = Date.max):
        day = max(start, self.start)
        end = min(end, self.end or Date.max)
        while day and day <= end:
            candidate = self._next_scheduled(day)
            if not candidate or candidate > end:
                return
            index = bisect_right(self.pauses, candidate)
            if index % 2:
                if index == len(self.pauses):
                    return
                day = self.pauses[index]
            else:
                yield candidate
                day = _shift(candidate, 1)

    def check_date(self, day: Date, *, historical=False):
        if not historical and not self.enabled:
            raise ValueError("medication is disabled")
        if day < self.start:
            raise ValueError("dose date precedes medication start")
        if self.end and day > self.end:
            raise ValueError("medication course ended before dose date")
        index = bisect_right(self.pauses, day)
        if index % 2 and not (historical and day == self.pauses[index - 1]):
            raise ValueError("medication was disabled on the dose date")
        if self.schedule != "as-needed" and self._next_scheduled(day) != day:
            raise ValueError("no dose scheduled on this date")

    @property
    def supply_status(self) -> str:
        if self.supply_milli is None:
            return "untracked"
        if self.supply_milli == 0:
            return "out"
        return "low" if self.supply_milli <= self.threshold_milli else "ok"


@dataclass(frozen=True)
class Dose(Record):
    id: int
    pet_id: int
    medication_id: int
    date: Date
    slot: int
    status: str
    time: str = ""
    who: str = ""
    note: str = ""
    reason: str = ""
    debited_milli: int = 0
    forced: bool = False

    def __post_init__(self):
        super().__post_init__()
        if self.status not in DOSE_STATUSES:
            raise ValueError(f"invalid dose status {self.status!r}")
        if self.status == "skipped":
            if not self.reason.strip():
                raise ValueError("skipped doses require a reason")
            if self.debited_milli or self.forced:
                raise ValueError("a skipped dose cannot consume supply or be forced")
        elif self.reason:
            raise ValueError("--reason is only for skipped doses; use --note instead")

    @property
    def key(self):
        return self.medication_id, self.date, self.slot

    @property
    def given(self):
        return self.status != "skipped"


@dataclass(frozen=True)
class Task(Record):
    id: int
    pet_id: int
    name: str
    start: Date
    interval: int | None = None
    weekdays: str = ""
    snooze_until: Date | None = None

    def __post_init__(self):
        super().__post_init__()
        if bool(self.interval) == bool(self.weekdays):
            raise ValueError("task requires exactly one of interval or weekdays")
        if self.snooze_until and self.snooze_until < self.start:
            raise ValueError("snooze cannot precede task start")

    def due(self, last_done: Date | None) -> Date:
        if self.interval:
            scheduled = last_done + timedelta(days=self.interval) if last_done else self.start
        else:
            first = last_done + timedelta(days=1) if last_done else self.start
            scheduled = first + timedelta(days=_weekday_offset(first, self.weekdays))
        if self.snooze_until and self.snooze_until <= scheduled:
            raise ValueError("snooze must be later than the original due date")
        return self.snooze_until or scheduled


@dataclass(frozen=True)
class Completion(Record):
    id: int
    pet_id: int
    task_id: int
    date: Date
    who: str = ""
    note: str = ""


@dataclass(frozen=True)
class Visit(Record):
    id: int
    pet_id: int
    date: Date
    reason: str
    time: str = ""
    clinic: str = ""
    cost_cents: int | None = None
    notes: str = ""
    follow_up: Date | None = None
    status: str = "scheduled"

    def __post_init__(self):
        super().__post_init__()
        if not self.reason.strip():
            raise ValueError("visit reason cannot be empty")
        if self.status not in VISIT_STATUSES:
            raise ValueError(f"invalid visit status {self.status!r}")
        if self.follow_up and self.follow_up < self.date:
            raise ValueError("follow-up cannot precede the visit")


@dataclass(frozen=True)
class Weight(Record):
    id: int
    pet_id: int
    date: Date
    kg: str
    note: str = ""

    def __post_init__(self):
        super().__post_init__()
        if not self.grams:
            raise ValueError("weight in kg must be positive")

    @property
    def grams(self) -> int:
        return quantity(self.kg)
