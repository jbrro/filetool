"""Read-only calendars, idea lists and spending reports."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date

from .models import LIVE, STATUSES, Idea, Person, record
from .storage import Database


def _live_counts(database: Database):
    return Counter(idea.person_id for idea in database.ideas.values() if idea.status in LIVE)


def listing(database: Database, today: date, include_archived=False) -> list[dict]:
    counts = _live_counts(database)
    upcoming_dates = defaultdict(list)
    for event in database.events():
        observed = next(event.dates(today), None)
        if observed:
            upcoming_dates[event.person_id].append((observed.isoformat(), event.label))
    rows = []
    for person in database.people.values():
        if include_archived or not person.archived:
            when, label = min(upcoming_dates[person.id], default=(None, None))
            rows.append({**record(person), "live_ideas": counts[person.id], "next_date": when, "next_occasion": label})
    return rows


def upcoming(database: Database, today: date, days: int, include_archived=False) -> list[dict]:
    live = _live_counts(database)
    purchases = Counter()
    for idea in database.ideas.values():
        if idea.status in ("bought", "wrapped"):
            purchases[idea.person_id, idea.occasion.casefold()] += idea.paid_cents
    deliveries = defaultdict(list)
    for gift in database.history.values():
        person_id = database.ideas[gift.idea_id].person_id
        deliveries[person_id, gift.occasion.casefold()].append(gift)
    rows = []
    for event in database.events():
        person = database.people[event.person_id]
        if person.archived and not include_archived:
            continue
        budget = person.budget_cents if event.budget_cents is None else event.budget_cents
        for index, observed in enumerate(event.dates(today, days)):
            by = event.buy_by(observed)
            purchased = index == 0 and event.key in purchases
            delivered = [gift for gift in deliveries[event.key] if gift.given_on >= by
                         and next(event.dates(gift.given_on), None) == observed] if index == 0 else []
            spent = (purchases[event.key] if purchased else 0) + sum(gift.actual_cents for gift in delivered)
            age = None
            if event.label == "birthday" and len(person.birthday) == 10:
                age = observed.year - int(person.birthday[:4])
            rows.append({
                "person_id": person.id, "name": person.name, "occasion": event.label, "date": observed.isoformat(),
                "days_left": (observed - today).days, "age": age, "buy_by": by.isoformat(),
                "overdue_to_buy": by < today and not purchased and not delivered,
                "purchased": purchased, "given": bool(delivered),
                "budget_cents": budget, "spent_cents": spent, "over_budget": budget is not None and spent > budget,
                "live_ideas": live[person.id], "no_ideas": live[person.id] == 0,
            })
    return sorted(rows, key=lambda row: (row["date"], row["name"].casefold(), row["occasion"].casefold()))


def history(database: Database, person: Person | None = None) -> list[dict]:
    rows = []
    for gift in database.history.values():
        idea = database.ideas[gift.idea_id]
        if person is None or person.id == idea.person_id:
            rows.append({**record(gift), "title": idea.title, "person_id": idea.person_id,
                         "name": database.people[idea.person_id].name})
    return sorted(rows, key=lambda row: (row["given_on"], row["idea_id"]), reverse=True)


def _expense(database: Database, idea: Idea):
    if idea.status == "given":
        gift = database.history[idea.id]
        return gift.actual_cents, idea.bought_on or gift.given_on, gift.occasion
    if idea.status in ("bought", "wrapped"):
        return idea.paid_cents, idea.bought_on, idea.occasion
    return None, None, None


def ideas(database: Database, person: Person | None = None, status=None, occasion=None, max_price=None) -> list[dict]:
    rows = []
    for idea in database.ideas.values():
        if person and idea.person_id != person.id or status and idea.status != status:
            continue
        gift = database.history.get(idea.id)
        label = gift.occasion if gift else idea.occasion
        if occasion is not None and label.casefold() != occasion.casefold():
            continue
        price = gift.actual_cents if gift else idea.paid_cents
        if price is None:
            price = idea.estimate_cents
        if max_price is not None and (price is None or price > max_price):
            continue
        rows.append({**record(idea), "name": database.people[idea.person_id].name, "price_cents": price,
                     "occasion": label})
    return rows


def show(database: Database, person: Person, today: date) -> dict:
    events = []
    for event in database.events():
        if event.person_id == person.id:
            observed = next(event.dates(today), None)
            events.append({**record(event), "next_date": observed.isoformat() if observed else None})
    grouped = {status: [] for status in STATUSES}
    for row in ideas(database, person):
        grouped[row["status"]].append(row)
    total = sum(_expense(database, idea)[0] or 0 for idea in database.ideas.values() if idea.person_id == person.id)
    return {"person": record(person), "occasions": events, "ideas": grouped,
            "history": history(database, person), "spent_cents": total}


def search(database: Database, query: str) -> dict:
    term = query.casefold()
    people = [record(person) for person in database.people.values()
              if any(term in text.casefold() for text in (person.name, person.relationship, person.notes))]
    matches = {person["id"] for person in people}
    fields = ("title", "why", "source", "detail", "occasion", "hiding")
    found = [row for row in ideas(database) if row["person_id"] in matches
             or any(term in row[key].casefold() for key in fields)]
    return {"people": people, "ideas": found}


def stats(database: Database, today: date, include_archived=False) -> dict:
    people = {person.id: person for person in database.people.values() if include_archived or not person.archived}
    budgets = {event.key: event.budget_cents for event in database.events() if event.budget_cents is not None}
    live = _live_counts(database)
    counts = dict.fromkeys(STATUSES, 0)
    by_person = {person.name: 0 for person in people.values()}
    by_occasion = Counter()
    over_budget = []
    this_year = 0
    given = 0
    for idea in database.ideas.values():
        if idea.person_id not in people:
            continue
        person = people[idea.person_id]
        counts[idea.status] += 1
        amount, when, occasion = _expense(database, idea)
        if amount is None:
            continue
        label = occasion or "other"
        by_person[person.name] += amount
        by_occasion[label.casefold()] += amount
        if when.year == today.year:
            this_year += amount
        if idea.status == "given":
            given += amount
        budget = budgets.get((person.id, occasion.casefold()), person.budget_cents)
        if budget is not None and amount > budget:
            over_budget.append({"idea_id": idea.id, "title": idea.title, "name": person.name, "occasion": label,
                                "price_cents": amount, "budget_cents": budget})
    events = upcoming(database, today, 90, include_archived)
    gifts = counts["given"]
    return {
        "ideas_by_status": counts, "spent_cents": sum(by_person.values()), "spent_this_year_cents": this_year,
        "by_person_cents": by_person, "by_occasion_cents": dict(by_occasion), "over_budget": over_budget,
        "average_gift_cents": (given * 2 + gifts) // (2 * gifts) if gifts else None,
        "occasions_30d": sum(event["days_left"] < 30 for event in events), "occasions_90d": len(events),
        "people_without_ideas": [person.name for person in people.values() if not live[person.id]],
    }
