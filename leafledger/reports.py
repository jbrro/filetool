"""Read-only reminders, care history and on-time statistics."""

from __future__ import annotations

from collections import Counter
from datetime import date

from .models import record
from .storage import Database


def _plants(database: Database, include_archived: bool):
    return [plant for plant in sorted(database.plants.values(), key=lambda plant: plant.id)
            if include_archived or not plant.archived]


def _schedule(database: Database, include_archived: bool):
    plans = (plan for plan in database.plans.values()
             if plan.enabled and (include_archived or not database.get(plan.plant_id).archived))
    return sorted(plans, key=lambda plan: (plan.due, plan.key))


def listing(database: Database, include_archived: bool) -> list[dict]:
    first = {}
    for plan in _schedule(database, include_archived):
        first.setdefault(plan.plant_id, plan)
    rows = []
    for plant in _plants(database, include_archived):
        plan = first.get(plant.id)
        rows.append({**record(plant), "next_due": plan.due.isoformat() if plan else None,
                     "task": plan.task if plan else None, "label": plan.label if plan else None})
    return rows


def reminders(database: Database, today: date, include_archived: bool, days: int | None = None) -> list[dict]:
    rows = []
    for plan in _schedule(database, include_archived):
        offset = (plan.due - today).days
        if days is None:
            if offset > 0:
                break
            timing = {"days_overdue": -offset}
        else:
            if offset < 0:
                continue
            if offset >= days:
                break
            timing = {"days_until": offset}
        plant = database.get(plan.plant_id)
        rows.append({"plant_id": plant.id, "name": plant.name, "location": plant.location,
                     "task": plan.task, "label": plan.label, "due": plan.due.isoformat(), **timing})
    return rows


def history(database: Database, plant_id=None, task=None, label=None, start=None, end=None, limit=None) -> list[dict]:
    if plant_id is not None:
        database.get(plant_id)
    if start and end and start > end:
        raise ValueError("--from cannot be later than --to")
    matches = [entry for entry in reversed(database.log)
               if (plant_id is None or entry.plant_id == plant_id)
               and (task is None or entry.task == task)
               and (label is None or entry.label.casefold() == label.casefold())
               and (start is None or entry.date >= start) and (end is None or entry.date <= end)]
    matches.sort(key=lambda entry: entry.date, reverse=True)
    return [{**record(entry), "name": database.get(entry.plant_id).name, "on_time": entry.on_time}
            for entry in matches[:limit]]


def show(database: Database, plant_id: int, limit: int) -> dict:
    plant = database.get(plant_id)
    plans = sorted((plan for plan in database.plans.values() if plan.plant_id == plant_id),
                   key=lambda plan: (not plan.enabled, plan.due, plan.key))
    return {
        "plant": record(plant),
        "plans": [{**record(plan), "due": plan.due.isoformat()} for plan in plans],
        "history": history(database, plant_id=plant_id, limit=limit),
    }


def _summary(completions, on_time, overdue, neglected):
    return {
        "completions": completions, "on_time": on_time,
        "on_time_pct": round(100 * on_time / completions, 2) if completions else None,
        "overdue": overdue, "most_neglected": neglected,
    }


def stats(database: Database, today: date, include_archived: bool) -> dict:
    plants = _plants(database, include_archived)
    selected = {plant.id for plant in plants}
    completions = Counter()
    on_time = Counter()
    for entry in database.log:
        if entry.plant_id in selected and entry.date <= today:
            completions[entry.plant_id] += 1
            on_time[entry.plant_id] += entry.on_time
    overdue = Counter()
    neglected = {}
    for row in reminders(database, today, include_archived):
        if not row["days_overdue"]:
            break
        overdue[row["plant_id"]] += 1
        neglected.setdefault(row["plant_id"], row)
    rows = []
    for plant in plants:
        summary = _summary(completions[plant.id], on_time[plant.id], overdue[plant.id], neglected.get(plant.id))
        rows.append({"plant_id": plant.id, "name": plant.name, **summary})
    total = _summary(completions.total(), on_time.total(), overdue.total(), next(iter(neglected.values()), None))
    return {"plants": rows, "total": total}
