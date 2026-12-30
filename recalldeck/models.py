"""Flashcards, graded reviews and input validation."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from datetime import date, timedelta


MIN_EASE = 1.3
MAX_EASE = 3.0
PASS_GRADE = 3


def parse_date(value: str) -> date:
    if isinstance(value, str):
        try:
            parsed = date.fromisoformat(value)
            if parsed.isoformat() == value:
                return parsed
        except ValueError:
            pass
    raise ValueError("expected a valid YYYY-MM-DD date")


def nonnegative_int(value: str) -> int:
    if not re.fullmatch(r"[0-9]+", value):
        raise ValueError("expected a non-negative integer")
    return int(value)


def positive_int(value: str) -> int:
    number = nonnegative_int(value)
    if number < 1:
        raise ValueError("expected a positive integer")
    return number


def label(value: str) -> str:
    if not isinstance(value, str) or not value.strip() or not value.strip().isprintable():
        raise ValueError("expected non-empty, single-line text")
    return value.strip()


def face(value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("card text must not be empty")
    if any(not char.isprintable() and char not in "\r\n\t" for char in value):
        raise ValueError("card text cannot contain controls other than tabs and line breaks")
    return value


def validate_grade(grade: int):
    if type(grade) is not int or not 0 <= grade <= 5:
        raise ValueError("grade must be an integer from 0 to 5")


@dataclass(frozen=True)
class Card:
    id: int
    deck: str
    front: str
    back: str
    created: date
    due: date
    tags: tuple[str, ...] = ()
    interval: int = 0
    ease: float = 2.5
    repetitions: int = 0
    lapses: int = 0
    last_grade: int | None = None
    suspended: bool = False

    def __post_init__(self):
        if type(self.id) is not int or self.id < 1:
            raise ValueError("card id must be a positive integer")
        if label(self.deck) != self.deck:
            raise ValueError("deck must not have surrounding whitespace")
        face(self.front)
        face(self.back)
        if not isinstance(self.tags, tuple) or any(label(tag) != tag for tag in self.tags):
            raise ValueError("expected a tuple of trimmed tags")
        if len({tag.casefold() for tag in self.tags}) != len(self.tags):
            raise ValueError("duplicate tag")
        if type(self.created) is not date or type(self.due) is not date or self.due < self.created:
            raise ValueError("expected creation and due dates with due on or after creation")
        for field in ("interval", "repetitions", "lapses"):
            number = getattr(self, field)
            if type(number) is not int or number < 0:
                raise ValueError(f"{field} must be a non-negative integer")
        if type(self.ease) not in (int, float) or not MIN_EASE <= self.ease <= MAX_EASE:
            raise ValueError(f"ease must be between {MIN_EASE} and {MAX_EASE}")
        if self.last_grade is not None:
            validate_grade(self.last_grade)
        if type(self.suspended) is not bool:
            raise ValueError("suspended must be a boolean")

    def record(self) -> dict:
        return {
            "id": self.id, "deck": self.deck, "front": self.front, "back": self.back,
            "created": self.created.isoformat(), "due": self.due.isoformat(), "tags": list(self.tags),
            "interval": self.interval, "ease": float(self.ease), "repetitions": self.repetitions,
            "lapses": self.lapses, "last_grade": self.last_grade, "suspended": self.suspended,
        }


@dataclass(frozen=True)
class Review:
    date: date
    card_id: int
    grade: int
    interval_before: int
    interval_after: int

    def __post_init__(self):
        if type(self.date) is not date or type(self.card_id) is not int or self.card_id < 1:
            raise ValueError("review needs a date and a positive card id")
        validate_grade(self.grade)
        if type(self.interval_before) is not int or self.interval_before < 0:
            raise ValueError("interval_before must be a non-negative integer")
        if type(self.interval_after) is not int or self.interval_after < 1:
            raise ValueError("interval_after must be a positive integer")

    def record(self) -> dict:
        return {
            "date": self.date.isoformat(), "card_id": self.card_id, "grade": self.grade,
            "interval_before": self.interval_before, "interval_after": self.interval_after,
        }


def summary(cards: list[Card], history: list[Review], today: date) -> dict:
    due = Counter(card.due for card in cards if not card.suspended)
    horizon = min(14, (date.max - today).days)
    days = [today + timedelta(days=offset) for offset in range(1, horizon + 1)]
    grades = [entry.grade for entry in history if entry.date <= today]
    passed = sum(grade >= PASS_GRADE for grade in grades)
    return {
        "total": len(cards), "suspended": sum(card.suspended for card in cards),
        "due_today": due[today], "overdue": sum(count for day, count in due.items() if day < today),
        "new": sum(card.last_grade is None for card in cards),
        "mature": sum(card.interval >= 21 for card in cards),
        "reviews": len(grades), "passed": passed,
        "retention_pct": round(100 * passed / len(grades), 2) if grades else None,
        "forecast_7d": sum(due[day] for day in days[:7]), "forecast_14d": sum(due[day] for day in days),
        "forecast": {day.isoformat(): due[day] for day in days},
    }
