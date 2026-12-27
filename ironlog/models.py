"""Exercise sessions, input validation and exact kilogram storage."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext


KG_PER_LB = Decimal("0.45359237")
UNITS = ("kg", "lb")


def decimal_text(value: Decimal) -> str:
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def parse_date(value: str) -> date:
    if isinstance(value, str):
        try:
            parsed = date.fromisoformat(value)
            if parsed.isoformat() == value:
                return parsed
        except ValueError:
            pass
    raise ValueError("expected a valid YYYY-MM-DD date")


def exercise_name(value: str) -> str:
    if not isinstance(value, str) or not value.strip() or not value.strip().isprintable():
        raise ValueError("exercise must be non-empty, single-line text")
    return value.strip()


def positive_int(value: str) -> int:
    if not re.fullmatch(r"[0-9]+", value) or int(value) < 1:
        raise ValueError("expected a positive integer")
    return int(value)


def parse_decimal(value: str, label: str) -> Decimal:
    if not isinstance(value, str) or not re.fullmatch(r"(?:[0-9]+\.)?[0-9]+|\.[0-9]+", value):
        raise ValueError(f"{label} must be a decimal number")
    return Decimal(value)


def parse_rpe(value: str) -> Decimal:
    number = parse_decimal(value, "RPE")
    if not 1 <= number <= 10:
        raise ValueError("RPE must be between 1 and 10")
    return number


@dataclass(frozen=True)
class WorkSet:
    reps: int
    kg: Decimal

    def __post_init__(self):
        if type(self.reps) is not int or self.reps < 1:
            raise ValueError("reps must be a positive integer")
        if self.kg <= 0:
            raise ValueError("weight must be positive")

    @property
    def volume(self) -> Decimal:
        return self.kg * self.reps

    @property
    def e1rm(self) -> Decimal:
        return self.kg * (30 + self.reps) / 30


def parse_sets(value: str, unit: str = "kg") -> tuple[WorkSet, ...]:
    if unit not in UNITS:
        raise ValueError("unit must be kg or lb")
    sets = []
    for part in value.split(","):
        match = re.fullmatch(r"\s*([0-9]+)\s*[xX]\s*(\S+)\s*", part)
        if not match:
            raise ValueError(f"invalid set {part!r}; expected REPSxWEIGHT, e.g. 8x60,6x65")
        reps = int(match[1])
        weight = parse_decimal(match[2], "weight")
        if unit == "lb":
            with localcontext() as context:
                context.prec = len(match[2]) + 8
                weight *= KG_PER_LB
        sets.append(WorkSet(reps, weight))
    return tuple(sets)


@dataclass(frozen=True)
class Session:
    id: int
    date: date
    exercise: str
    sets: tuple[WorkSet, ...]
    note: str = ""
    rpe: Decimal | None = None

    @property
    def volume(self) -> Decimal:
        return sum(work.volume for work in self.sets)

    @property
    def best_e1rm(self) -> Decimal:
        return max(work.e1rm for work in self.sets)

    @property
    def rpe_text(self) -> str:
        return decimal_text(self.rpe) if self.rpe is not None else ""

    def record(self) -> dict:
        return {
            "id": self.id,
            "date": self.date.isoformat(),
            "exercise": self.exercise,
            "sets": [{"reps": work.reps, "kg": decimal_text(work.kg)} for work in self.sets],
            "note": self.note,
            "rpe": self.rpe_text or None,
        }


def sample_sessions() -> list[Session]:
    return [
        Session(1, date(2026, 12, 7), "Squat", parse_sets("8x60,8x60,6x65")),
        Session(2, date(2026, 12, 9), "Bench press", parse_sets("8x45,8x45")),
        Session(3, date(2026, 12, 14), "Squat", parse_sets("6x70,6x70"), "Beltless", Decimal("8")),
        Session(4, date(2026, 12, 16), "Bench press", parse_sets("5x50,5x50,5x50")),
        Session(5, date(2026, 12, 21), "Squat", parse_sets("5x75,8x65"), "New top set", Decimal("8.5")),
    ]
