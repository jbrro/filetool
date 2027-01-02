"""Read-only household views, reminders and slot-based adherence."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, timedelta

from .models import Medication, Pet, decimal, record
from .storage import Database, SECTIONS


def medication_row(med: Medication, today: date) -> dict:
    return {**record(med), "enabled": med.enabled, "active": med.active(today),
            "dose": decimal(med.dose_milli), "supply": decimal(med.supply_milli),
            "threshold": decimal(med.threshold_milli), "supply_status": med.supply_status}


def weight_trend(database: Database, pet: Pet, today: date) -> dict:
    entries = sorted((item for item in database.weights.values() if item.pet_id == pet.id),
                     key=lambda item: (item.date, item.id))
    rows = [record(item) for item in entries]
    if not entries:
        return {"pet": pet.name, "weights": [], "trend": None}
    latest = entries[-1].grams

    def change(days):
        baseline = next((item for item in reversed(entries) if (today - item.date).days >= days), entries[0])
        return decimal(latest - baseline.grams)

    trend = {"latest_kg": decimal(latest), "change_kg": decimal(latest - entries[0].grams),
             "change_30d_kg": change(30), "change_90d_kg": change(90),
             "min_kg": decimal(min(item.grams for item in entries)),
             "max_kg": decimal(max(item.grams for item in entries))}
    return {"pet": pet.name, "weights": rows, "trend": trend}


def _summary(days, today):
    counts = Counter()
    streak = 0
    for day in sorted(days):
        daily = days[day]
        counts.update(daily)
        if daily["given"] == daily["scheduled"]:
            streak += 1
        elif day != today or daily["skipped"]:
            streak = 0
    result = {key: counts[key] for key in ("scheduled", "given", "late", "skipped", "missed", "pending",
                                          "timed", "on_time")}
    result["on_time_pct"] = round(100 * counts["on_time"] / counts["timed"], 2) if counts["timed"] else None
    result["streak"] = streak
    return result


class Reports:
    def __init__(self, database: Database, today: date, include_archived=False):
        self.db = database
        self.today = today
        self.pets = {pet.id: pet for pet in sorted(database.pets.values(), key=lambda item: item.id)
                     if include_archived or not pet.archived}
        self.latest = database.last_done()
        self.slots = {}
        self.administrations = Counter()
        for entry in sorted(database.doses.values(), key=lambda dose: dose.id):
            if entry.given:
                self.administrations[entry.key] += 1
            previous = self.slots.get(entry.key)
            if not previous or not previous.given:
                self.slots[entry.key] = entry

    def _meds(self, pet=None, medication=None):
        rows = [med for med in self.db.medications.values() if med.pet_id in self.pets
                and (not pet or med.pet_id == pet.id)]
        if medication:
            rows = [med for med in rows if med.name.casefold() == medication.casefold()]
            if not rows:
                raise ValueError(f"unknown medication {medication!r}")
        return sorted(rows, key=lambda med: (med.pet_id, med.id))

    def meds(self, pet=None):
        return [{**medication_row(med, self.today), "pet": self.pets[med.pet_id].name} for med in self._meds(pet)]

    def _tasks(self, pet=None):
        rows = []
        for task in self.db.tasks.values():
            if task.pet_id not in self.pets or (pet and task.pet_id != pet.id):
                continue
            last = self.latest.get(task.id)
            due = task.due(last)
            rows.append({**record(task), "pet": self.pets[task.pet_id].name, "last_done": str(last) if last else None,
                         "due": str(due), "days_left": (due - self.today).days, "overdue": due < self.today})
        return sorted(rows, key=lambda row: (row["due"], row["id"]))

    def _visits(self, pet=None, *, upcoming=False, follow_up=False):
        rows = []
        for visit in self.db.visits.values():
            if visit.pet_id not in self.pets or (pet and visit.pet_id != pet.id):
                continue
            day = visit.follow_up if follow_up else visit.date
            if follow_up and (not day or visit.status == "cancelled"):
                continue
            if upcoming and (visit.status != "scheduled" or day < self.today):
                continue
            rows.append({**record(visit), "pet": self.pets[visit.pet_id].name, "days_left": (day - self.today).days})
        return sorted(rows, key=lambda row: (row["days_left"], row["time"], row["id"]))

    def _dose_slots(self, med, end):
        for day in med.dates(self.today, end):
            for slot in range(1, med.slots + 1):
                entry = self.slots.get((med.id, day, slot))
                yield {"pet": self.pets[med.pet_id].name, "pet_id": med.pet_id, "medication": med.name,
                       "medication_id": med.id, "date": str(day), "slot": slot, "scheduled_time": med.slot_time(slot),
                       "dose": decimal(med.dose_milli), "unit": med.unit, "instructions": med.instructions,
                       "status": entry.status if entry else "pending", "dose_id": entry.id if entry else None,
                       "administrations": self.administrations[med.id, day, slot],
                       "time": entry.time if entry else "", "who": entry.who if entry else "",
                       "reason": entry.reason if entry else "", "note": entry.note if entry else ""}

    def agenda(self, days: int):
        end = self.today + timedelta(days=days)
        doses = [row for med in self._meds() for row in self._dose_slots(med, end)]
        doses.sort(key=_slot_order)
        return {"through": str(end), "doses": doses,
                "tasks": [row for row in self._tasks() if row["days_left"] <= days],
                "visits": [row for row in self._visits(upcoming=True) if row["days_left"] <= days],
                "follow_ups": [row for row in self._visits(follow_up=True) if row["days_left"] <= days],
                "refills": [row for row in self.meds() if row["active"] and row["supply_status"] in ("low", "out")]}

    def listing(self):
        doses, tasks, visits = {}, {}, {}
        for med in self._meds():
            pending = next((row for row in self._dose_slots(med, date.max) if row["status"] == "pending"), None)
            if pending and (med.pet_id not in doses or _slot_order(pending) < _slot_order(doses[med.pet_id])):
                doses[med.pet_id] = pending
        for row in self._tasks():
            tasks.setdefault(row["pet_id"], row)
        for row in self._visits(upcoming=True):
            visits.setdefault(row["pet_id"], row)
        return [{**record(pet), "age": pet.age(self.today), "next_dose": doses.get(pet.id),
                 "next_task": tasks.get(pet.id), "next_visit": visits.get(pet.id)} for pet in self.pets.values()]

    def history(self, pet=None, medication=None, start=None, end=None, status=None, limit=None):
        if start and end and start > end:
            raise ValueError("--from cannot be later than --to")
        selected = {med.id for med in self._meds(pet, medication)}
        rows = []
        for dose in self.db.doses.values():
            if dose.medication_id in selected:
                rows.append({**record(dose), "type": "dose", "pet": self.pets[dose.pet_id].name,
                             "medication": self.db.medications[dose.medication_id].name})
        if not medication:
            for entry in self.db.completions.values():
                if entry.pet_id in self.pets and (not pet or entry.pet_id == pet.id):
                    rows.append({**record(entry), "type": "task", "pet": self.pets[entry.pet_id].name,
                                 "task": self.db.tasks[entry.task_id].name, "status": "done"})
        matches = [row for row in rows if (not start or row["date"] >= str(start))
                   and (not end or row["date"] <= str(end)) and (not status or row["status"] == status)]
        return sorted(matches, key=lambda row: (row["date"], row["id"]), reverse=True)[:limit]

    def show(self, pet, limit):
        doses = [row for row in self.history(pet) if row["type"] == "dose"]
        return {"pet": {**record(pet), "age": pet.age(self.today)}, "medications": self.meds(pet),
                "tasks": self._tasks(pet), "recent_doses": doses[:limit], "visits": self._visits(pet),
                "trend": weight_trend(self.db, pet, self.today)["trend"]}

    def stats(self):
        week_start = self.today - timedelta(days=self.today.weekday())
        month_start = self.today.replace(day=1)
        given = [entry.date for entry in self.db.doses.values() if entry.pet_id in self.pets and entry.given]
        active = [med for med in self._meds() if med.active(self.today)]
        return {"pets": len(self.pets), "active_meds": len(active),
                "doses_this_week": sum(day >= week_start for day in given),
                "doses_this_month": sum(day >= month_start for day in given),
                "overdue_tasks": sum(row["overdue"] for row in self._tasks()),
                "low_supply_meds": sum(med.supply_status in ("low", "out") for med in active),
                "upcoming_visits": len(self._visits(upcoming=True))}

    def adherence(self, start: date, end: date, pet=None, medication=None):
        if start > end or end > self.today:
            raise ValueError("adherence requires --from <= --to <= today")
        rows = []
        overall = defaultdict(Counter)
        for med in self._meds(pet, medication):
            if med.schedule == "as-needed":
                continue
            daily = defaultdict(Counter)
            for day in med.dates(start, end):
                for slot in range(1, med.slots + 1):
                    self._count_slot(daily[day], med, day, slot)
            for day in med.pauses[::2]:
                if start <= day <= end:
                    for slot in range(1, med.slots + 1):
                        if (med.id, day, slot) in self.slots:
                            self._count_slot(daily[day], med, day, slot)
            for day, counts in daily.items():
                overall[day].update(counts)
            rows.append({"pet": self.pets[med.pet_id].name, "medication": med.name, "medication_id": med.id,
                         **_summary(daily, self.today)})
        return {"from": str(start), "to": str(end), "medications": rows, "overall": _summary(overall, self.today)}

    def _count_slot(self, counts, med, day, slot):
        counts["scheduled"] += 1
        entry = self.slots.get((med.id, day, slot))
        if not entry:
            counts["missed" if day < self.today else "pending"] += 1
        elif not entry.given:
            counts["skipped"] += 1
        else:
            counts["given"] += 1
            counts["late"] += entry.status == "late"
            if med.slot_time(slot) and entry.time:
                counts["timed"] += 1
                counts["on_time"] += entry.status != "late"

    def search(self, query):
        matches = []
        for kind, section in SECTIONS.items():
            for item in getattr(self.db, section).values():
                pet_id = item.id if kind == "pet" else item.pet_id
                if pet_id not in self.pets:
                    continue
                row = record(item)
                hits = {name: value for name, value in row.items()
                        if isinstance(value, str) and query.casefold() in value.casefold()}
                if hits:
                    matches.append({"type": kind, "id": item.id, "pet": self.pets[pet_id].name, "matches": hits})
        return matches


def _slot_order(row):
    return row["date"], row["scheduled_time"] or "24:00", row["medication_id"], row["slot"]
