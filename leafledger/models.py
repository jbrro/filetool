"""Validated plants, care schedules and dated completions."""

from __future__ import annotations

from dataclasses import dataclass, fields, replace
from datetime import date, timedelta


TASKS = ("water", "fertilize", "mist", "prune", "repot", "rotate", "custom")
PlanKey = tuple[int, str, str]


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
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        number = int(value)
        if number > 0:
            return number
    raise ValueError("expected a positive integer")


def _positive(value: int, field: str):
    if type(value) is not int or value < 1:
        raise ValueError(f"{field} must be a positive integer")


def _text(value: str, field: str, required=False):
    if not isinstance(value, str) or not value.isprintable() or value.strip() != value or (required and not value):
        qualifier = "non-empty, " if required else ""
        raise ValueError(f"{field} must be {qualifier}trimmed single-line text")


def _notes(value: str):
    if not isinstance(value, str) or any(not char.isprintable() and char not in "\t\r\n" for char in value):
        raise ValueError("notes must be text without controls other than tabs and line breaks")


def plan_key(plant_id: int, task: str, label: str) -> PlanKey:
    _positive(plant_id, "plant id")
    if task not in TASKS:
        raise ValueError(f"unknown task {task!r}; expected one of {', '.join(TASKS)}")
    _text(label, "label", required=task == "custom")
    if task != "custom" and label:
        raise ValueError("only custom tasks take a label")
    return plant_id, task, label.casefold()


def record(item) -> dict:
    result = {}
    for field in fields(item):
        value = getattr(item, field.name)
        result[field.name] = value.isoformat() if isinstance(value, date) else value
    return result


@dataclass(frozen=True)
class Plant:
    id: int
    name: str
    species: str = ""
    location: str = ""
    notes: str = ""
    acquired: date | None = None
    archived: bool = False

    def __post_init__(self):
        _positive(self.id, "plant id")
        _text(self.name, "name", required=True)
        _text(self.species, "species")
        _text(self.location, "location")
        _notes(self.notes)
        if self.acquired is not None and type(self.acquired) is not date:
            raise ValueError("acquired must be a date or null")
        if type(self.archived) is not bool:
            raise ValueError("archived must be a boolean")


@dataclass(frozen=True)
class Plan:
    plant_id: int
    task: str
    interval: int
    start: date
    anchor: date
    label: str = ""
    enabled: bool = True
    snooze_until: date | None = None

    def __post_init__(self):
        plan_key(self.plant_id, self.task, self.label)
        _positive(self.interval, "interval")
        if type(self.start) is not date or type(self.anchor) is not date or self.anchor < self.start:
            raise ValueError("plan anchor must be on or after its start date")
        if self.interval > (date.max - self.anchor).days:
            raise ValueError("next due date exceeds 9999-12-31")
        if type(self.enabled) is not bool:
            raise ValueError("enabled must be a boolean")
        if self.snooze_until is not None and type(self.snooze_until) is not date:
            raise ValueError("snooze_until must be a date or null")

    @property
    def key(self) -> PlanKey:
        return plan_key(self.plant_id, self.task, self.label)

    @property
    def due(self) -> date:
        scheduled = self.anchor + timedelta(days=self.interval)
        return max(scheduled, self.snooze_until or scheduled)

    def snooze(self, until: date | None, today: date) -> Plan:
        if until is not None and until < today:
            raise ValueError("snooze date cannot be in the past")
        return replace(self, snooze_until=until)

    def complete(self, when: date, today: date, amount="", note="") -> tuple[Plan, Entry]:
        if not self.enabled:
            raise ValueError("cannot complete a disabled plan")
        if when > today:
            raise ValueError("done date cannot be in the future")
        if when < self.anchor:
            raise ValueError(f"done date cannot be before the current anchor ({self.anchor})")
        entry = Entry(self.plant_id, self.task, self.label, when, self.due, amount, note)
        return replace(self, anchor=when, snooze_until=None), entry


@dataclass(frozen=True)
class Entry:
    plant_id: int
    task: str
    label: str
    date: date
    due: date
    amount: str = ""
    note: str = ""
    retired: bool = False

    def __post_init__(self):
        plan_key(self.plant_id, self.task, self.label)
        if type(self.date) is not date or type(self.due) is not date or self.due == date.min:
            raise ValueError("log needs a completion date and a valid due date")
        _text(self.amount, "amount")
        _notes(self.note)
        if type(self.retired) is not bool:
            raise ValueError("retired must be a boolean")

    @property
    def key(self) -> PlanKey:
        return plan_key(self.plant_id, self.task, self.label)

    @property
    def on_time(self) -> bool:
        return self.date <= self.due
