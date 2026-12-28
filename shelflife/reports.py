"""Expiry order, restocking suggestions and dated consumption summaries."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal, ROUND_HALF_UP, localcontext

from .models import STATUSES, Item, decimal_text, quantity_sum


def item_row(item: Item, today: date) -> dict:
    expiry = item.effective_expiry
    return {
        **item.record(),
        "effective_expiry": expiry.isoformat() if expiry else None,
        "days_left": (expiry - today).days if expiry else None,
    }


def select(items, location=None, category=None, status="active", search=None) -> list[Item]:
    def urgency(item):
        expiry = item.effective_expiry
        return expiry is None, expiry, item.id

    matches = (
        item for item in items
        if (status == "all" or item.status == status)
        and (location is None or item.location == location.casefold())
        and (category is None or item.category.casefold() == category.casefold())
        and (search is None or any(search.casefold() in value.casefold()
                                   for value in (item.name, item.category, item.note)))
    )
    return sorted(matches, key=urgency)


def expiring(items, today: date, days: int) -> dict:
    result = {"as_of": today.isoformat(), "days": days, "expired": [], "today": [], "within": []}
    for item in select(items):
        row = item_row(item, today)
        remaining = row["days_left"]
        if remaining is None or remaining > days:
            break
        group = "expired" if remaining < 0 else "today" if remaining == 0 else "within"
        result[group].append(row)
    return result


def shopping(items, today: date) -> dict:
    in_stock = set()
    finished = {}
    suggestions = []
    for item in items:
        name = item.name.casefold()
        if item.status == "active":
            in_stock.add(name)
            if item.low_threshold is not None and item.quantity <= item.low_threshold:
                suggestions.append((item, "low"))
        else:
            when = item.history[-1].date
            if 0 <= (today - when).days < 30:
                previous = finished.get(name)
                if previous is None or (when, item.id) > (previous.history[-1].date, previous.id):
                    finished[name] = item
    suggestions.extend((item, "out") for name, item in finished.items() if name not in in_stock)
    suggestions.sort(key=lambda pair: (pair[0].name.casefold(), pair[0].id))
    return {
        "as_of": today.isoformat(),
        "items": [{**item_row(item, today), "reason": reason} for item, reason in suggestions],
    }


def _rate(used: Decimal, wasted: Decimal) -> str:
    total = used + wasted
    return format(wasted * 100 / total, ".2f") if total else "0.00"


def _period(items, today: date, days: int | None) -> dict:
    quantities = defaultdict(lambda: {"used": [], "wasted": []})
    values = {"used": Decimal(0), "wasted": Decimal(0)}
    for item in items:
        amounts = defaultdict(list)
        for event in item.history:
            age = (today - event.date).days
            if age >= 0 and (days is None or age < days):
                amounts[event.kind].append(event.quantity)
        if not amounts:
            continue
        original = item.original_quantity
        for kind, parts in amounts.items():
            amount = quantity_sum(parts)
            quantities[item.unit][kind].append(amount)
            if item.price is not None:
                values[kind] += item.price * amount / original

    by_unit = {}
    for unit, totals in sorted(quantities.items()):
        used = quantity_sum(totals["used"])
        wasted = quantity_sum(totals["wasted"])
        by_unit[unit] = {
            "used": decimal_text(used), "wasted": decimal_text(wasted), "waste_rate_pct": _rate(used, wasted),
        }
    return {
        "by_unit": by_unit,
        "used_value": format(values["used"], ".2f"),
        "wasted_value": format(values["wasted"], ".2f"),
        "value_waste_rate_pct": _rate(values["used"], values["wasted"]),
    }


def stats(items, today: date) -> dict:
    locations = Counter(item.location for item in items)
    statuses = Counter(item.status for item in items)
    periods = (("30d", 30), ("90d", 90), ("all", None))
    with localcontext() as context:
        context.rounding = ROUND_HALF_UP
        return {
            "as_of": today.isoformat(),
            "by_location": dict(sorted(locations.items())),
            "by_status": {status: statuses[status] for status in STATUSES},
            "periods": {label: _period(items, today, days) for label, days in periods},
        }
