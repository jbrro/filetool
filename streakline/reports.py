"""Daily and ISO-week scoring shared by reminders, summaries and calendars."""

from __future__ import annotations

from collections import Counter
from datetime import date, timedelta

from .models import DAYS, SCHEDULES, Habit


WINDOWS = {"7d": 7, "30d": 30, "90d": 90, "all": None}
SYMBOLS = {"done": "#", "skipped": "s", "missed": "x", "due": "?", "off": "-", "outside": " "}


def monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


class Timeline:
    def __init__(self, habit: Habit, today: date):
        self.habit = habit
        self.today = today
        self.entries = {entry.date: entry for entry in habit.checkins if entry.date <= today}
        self.week_counts = Counter()
        self.week_skips = set()
        if habit.schedule:
            self.days = SCHEDULES.get(habit.schedule, habit.schedule.split(","))
        else:
            self.days = DAYS
            for entry in self.entries.values():
                start = monday(entry.date)
                if entry.skipped:
                    self.week_skips.add(start)
                else:
                    self.week_counts[start] += entry.count

    def day_status(self, day: date) -> str:
        if day < self.habit.started or day > self.today:
            return "outside"
        if day in self.entries:
            return "skipped" if self.entries[day].skipped else "done"
        if self.habit.target_per_week or DAYS[day.weekday()] not in self.days:
            return "off"
        return "due" if day == self.today else "missed"

    def week_status(self, start: date) -> str:
        if self.week_counts[start] >= self.habit.target_per_week:
            return "done"
        if start == monday(self.today):
            return "due"
        return "skipped" if start in self.week_skips else "missed"

    def periods(self):
        first = self.habit.started
        last = self.today.toordinal()
        if first > self.today:
            return
        if self.habit.target_per_week:
            for ordinal in range(monday(first).toordinal(), last + 1, 7):
                end = date.fromordinal(min(ordinal + 6, last))
                yield end, self.week_status(date.fromordinal(ordinal))
        else:
            for ordinal in range(first.toordinal(), last + 1):
                day = date.fromordinal(ordinal)
                if DAYS[day.weekday()] in self.days:
                    yield day, self.day_status(day)

    def stats(self) -> dict:
        current = longest = 0
        totals = {key: {"completed": 0, "opportunities": 0} for key in WINDOWS}
        for day, status in self.periods():
            if status in ("skipped", "due"):
                continue
            completed = status == "done"
            current = current + 1 if completed else 0
            longest = max(longest, current)
            age = (self.today - day).days
            for key, days in WINDOWS.items():
                if days is None or age < days:
                    totals[key]["completed"] += int(completed)
                    totals[key]["opportunities"] += 1
        for row in totals.values():
            size = row["opportunities"]
            row["rate_pct"] = round(100 * row["completed"] / size, 2) if size else None
        habit = self.habit
        return {
            "id": habit.id, "name": habit.name, "archived": habit.archived,
            "schedule": habit.schedule, "target_per_week": habit.target_per_week,
            "streak_unit": "weeks" if habit.target_per_week else "days",
            "current_streak": current, "longest_streak": longest, "completion": totals,
        }

    def previous_miss(self) -> dict | None:
        if self.habit.target_per_week:
            start = monday(self.today)
            if self.habit.started < start:
                previous = start - timedelta(days=7)
                if self.week_status(previous) == "missed":
                    return {"date": (start - timedelta(days=1)).isoformat(),
                            "target_per_week": self.habit.target_per_week, "week_count": self.week_counts[previous]}
        else:
            elapsed = (self.today - self.habit.started).days
            for offset in range(1, min(7, elapsed) + 1):
                previous = self.today - timedelta(days=offset)
                if DAYS[previous.weekday()] in self.days:
                    if self.day_status(previous) == "missed":
                        return {"date": previous.isoformat()}
                    break
        return None

    def reminder(self, groups: dict):
        habit = self.habit
        if habit.archived or habit.started > self.today:
            return
        row = {"id": habit.id, "name": habit.name}
        missed = self.previous_miss()
        if missed:
            groups["missed"].append({**row, **missed})
        status = self.day_status(self.today)
        if habit.target_per_week:
            start = monday(self.today)
            row.update(target_per_week=habit.target_per_week, week_count=self.week_counts[start])
            week = self.week_status(start)
            if status != "skipped" or week == "done":
                status = week
        if status != "off":
            groups[status].append(row)

    def heatmap(self, weeks: int) -> list[dict]:
        last = monday(self.today).toordinal()
        rows = []
        for ordinal in range(max(1, last - 7 * (weeks - 1)), last + 1, 7):
            start = date.fromordinal(ordinal)
            cells = []
            for offset in range(7):
                if ordinal + offset > self.today.toordinal():
                    cells.append(" ")
                else:
                    day = date.fromordinal(ordinal + offset)
                    cells.append(SYMBOLS[self.day_status(day)])
            row = {"monday": start.isoformat(), "days": "".join(cells)}
            end = min(ordinal + 6, self.today.toordinal())
            if self.habit.target_per_week and end >= self.habit.started.toordinal():
                row.update(count=self.week_counts[start], status=self.week_status(start))
            rows.append(row)
        return rows


def today_view(habits, today: date) -> dict:
    groups = {"due": [], "done": [], "skipped": [], "missed": []}
    for habit in habits:
        Timeline(habit, today).reminder(groups)
    return {"as_of": today.isoformat(), **groups}


def history(habits, today: date) -> list[dict]:
    rows = [{"id": habit.id, "name": habit.name, **entry.record()}
            for habit in habits for entry in habit.checkins if entry.date <= today]
    return sorted(rows, key=lambda row: (row["date"], -row["id"]), reverse=True)
