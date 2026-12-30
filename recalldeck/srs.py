"""Pure, date-explicit SM-2 scheduling."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta

from .models import MAX_EASE, MIN_EASE, PASS_GRADE, Card, validate_grade


GRADES = {"again": 0, "hard": 3, "good": 4, "easy": 5}


def parse_grade(value: str | int) -> int:
    if isinstance(value, str):
        token = value.strip().casefold()
        if token in GRADES:
            return GRADES[token]
        if len(token) == 1 and token in "012345":
            return int(token)
        raise ValueError("expected grade 0-5 or again, hard, good, easy")
    validate_grade(value)
    return value


def schedule(card: Card, grade: str | int, today: date) -> Card:
    """Return a new card, using the *previous* ease for interval growth."""
    grade = parse_grade(grade)
    if card.suspended:
        raise ValueError(f"card {card.id} is suspended; resume it before reviewing")
    if type(today) is not date or today < card.created:
        raise ValueError(f"review date must be on or after creation of card {card.id}")

    failed = grade < PASS_GRADE
    repetitions = 0 if failed else card.repetitions + 1
    if repetitions <= 1:
        interval = 1
    elif repetitions == 2:
        interval = 6
    else:
        interval = round(card.interval * card.ease)
    if interval > (date.max - today).days:
        raise ValueError(f"next due date for card {card.id} exceeds the calendar")

    distance = 5 - grade
    ease = round(card.ease + 0.1 - distance * (0.08 + distance * 0.02), 2)
    return replace(
        card, due=today + timedelta(days=interval), interval=interval,
        ease=max(MIN_EASE, min(MAX_EASE, ease)), repetitions=repetitions,
        lapses=card.lapses + int(failed), last_grade=grade,
    )
