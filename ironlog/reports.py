"""Chronological session views, set records and calendar-week aggregates."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP, localcontext

from .models import KG_PER_LB, Session, WorkSet, decimal_text


def measure(kg: Decimal, unit: str) -> str:
    with localcontext() as context:
        context.rounding = ROUND_HALF_UP
        amount = kg if unit == "kg" else kg / KG_PER_LB
        return format(amount, ".2f")


def set_text(work: WorkSet, unit: str) -> str:
    weight = decimal_text(work.kg) if unit == "kg" else measure(work.kg, unit)
    return f"{work.reps}x{weight}"


def session_row(session: Session, unit: str) -> dict:
    return {
        "id": session.id,
        "date": session.date.isoformat(),
        "exercise": session.exercise,
        "sets": ",".join(set_text(work, unit) for work in session.sets),
        "rpe": session.rpe_text or None,
        "volume": measure(session.volume, unit),
        "best_e1rm": measure(session.best_e1rm, unit),
        "note": session.note,
    }


def select(sessions, exercise=None, since=None, until=None) -> list[Session]:
    matches = (
        session for session in sessions
        if (exercise is None or session.exercise.casefold() == exercise.casefold())
        and (since is None or session.date >= since)
        and (until is None or session.date <= until)
    )
    return sorted(matches, key=lambda session: (session.date, session.id))


def _by_exercise(sessions):
    groups = defaultdict(list)
    for session in sessions:
        groups[session.exercise.casefold()].append(session)
    for key in sorted(groups):
        yield groups[key]


def personal_records(sessions: list[Session], unit: str) -> list[dict]:
    records = []
    metrics = (("max_weight", "kg"), ("best_e1rm", "e1rm"), ("max_set_volume", "volume"))
    for group in _by_exercise(sessions):
        lifts = [(session, work) for session in group for work in session.sets]
        for label, attribute in metrics:
            session, work = max(lifts, key=lambda pair: getattr(pair[1], attribute))
            records.append({
                "exercise": group[0].exercise,
                "record": label,
                "value": measure(getattr(work, attribute), unit),
                "set": set_text(work, unit),
                "date": session.date.isoformat(),
                "id": session.id,
            })
    return records


def stats(sessions, as_of: date, weeks: int, unit: str, exercise=None) -> dict:
    sessions = select(sessions, exercise, until=as_of)
    exercises = []
    for group in _by_exercise(sessions):
        exercises.append({
            "exercise": group[0].exercise,
            "sessions": len(group),
            "sets": sum(len(session.sets) for session in group),
            "reps": sum(work.reps for session in group for work in session.sets),
            "volume": measure(sum(session.volume for session in group), unit),
            "best_e1rm": measure(max(session.best_e1rm for session in group), unit),
            "last_date": group[-1].date.isoformat(),
        })

    monday = as_of - timedelta(days=as_of.weekday())
    first = monday - timedelta(weeks=weeks - 1)
    totals = [Decimal(0)] * weeks
    for session in sessions:
        if session.date >= first:
            totals[(session.date - first).days // 7] += session.volume
    weekly = [
        {"week_start": (first + timedelta(weeks=index)).isoformat(), "volume": measure(total, unit)}
        for index, total in enumerate(totals)
    ]
    return {"unit": unit, "as_of": as_of.isoformat(), "exercises": exercises, "weekly": weekly}
