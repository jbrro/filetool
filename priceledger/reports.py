"""Price comparisons, product history, store coverage and shopping estimates."""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from fractions import Fraction
from statistics import median

from .models import BASE, BASIS, Observation, Product, pack_size, price_units, quantity, record, rounded
from .storage import Database


def _products(database: Database, include_archived=True):
    histories = defaultdict(list)
    for row in database.observations.values():
        histories[row.product_id].append(row)
    for product in sorted(database.products.values(), key=lambda item: item.name.casefold()):
        if include_archived or not product.archived:
            yield product, sorted(histories[product.id], key=lambda row: row.order)


def _by_store(history):
    groups = defaultdict(list)
    for row in history:
        groups[row.store.casefold()].append(row)
    return groups


def _usual(history):
    return median(row.unit_cents for row in history) if history else None


def _summary(history):
    low = min(reversed(history), key=lambda row: row.unit_cents, default=None)
    last = history[-1] if history else None
    return {
        "observations": len(history), "usual_cents": _usual(history),
        "lowest_cents": low.unit_cents if low else None, "lowest_store": low.store if low else None,
        "lowest_date": low.date.isoformat() if low else None, "last_cents": last.unit_cents if last else None,
        "last_store": last.store if last else None, "last_date": last.date.isoformat() if last else None,
    }


def _target(product, price):
    if product.target_cents is not None and price is not None:
        return price <= product.target_cents
    return None


def _product_row(product, history):
    summary = _summary(history)
    return {**record(product), **summary, "basis": BASIS[product.kind],
            "target_met": _target(product, summary["last_cents"])}


def listing(database: Database, include_archived=False) -> list[dict]:
    return [_product_row(product, history) for product, history in _products(database, include_archived)]


def observation(row: Observation) -> dict:
    return {**record(row), "base_quantity": row.size, "unit_cents": row.unit_cents}


def search(database: Database, query: str) -> list[dict]:
    matches = []
    needle = query.casefold()
    for product, history in _products(database):
        fields = (product.name, product.brand, product.category, product.notes)
        rows = [observation(row) for row in reversed(history)
                if needle in row.store.casefold() or needle in row.note.casefold()]
        if rows or any(needle in field.casefold() for field in fields):
            matches.append({**_product_row(product, history), "matching_observations": rows})
    return matches


def _percent(value, reference):
    if value is None or reference is None:
        return None
    return (value - reference) * 100 / reference


def trend(history: list[Observation], today: date) -> dict:
    recent = _usual([row for row in history if 0 <= (today - row.date).days < 90])
    earlier = _usual([row for row in history if 90 <= (today - row.date).days < 180])
    return {"recent_cents": recent, "earlier_cents": earlier, "change_percent": _percent(recent, earlier)}


def show(database: Database, product: Product, today: date) -> dict:
    history = database.history(product.id)
    stores = [{"store": rows[-1].store, **_summary(rows)} for _, rows in sorted(_by_store(history).items())]
    return {"product": _product_row(product, history), "stores": stores, "trend": trend(history, today),
            "history": [observation(row) for row in reversed(history)]}


def stores(database: Database) -> list[dict]:
    totals = {}
    for _, history in _products(database):
        low = min((row.unit_cents for row in history), default=None)
        for key, rows in _by_store(history).items():
            entry = totals.setdefault(key, {"store": rows[0].store, "products": 0, "observations": 0, "cheapest": 0})
            entry["products"] += 1
            entry["observations"] += len(rows)
            if any(row.unit_cents == low for row in rows):
                entry["cheapest"] += 1
    return [totals[key] for key in sorted(totals)]


def verdict(price: Fraction, usual: Fraction, low: Fraction, high: Fraction) -> str:
    if price < low:
        return "cheapest ever"
    if price > high:
        return "most expensive"
    if price * 100 < usual * 95:
        return "below usual"
    if price * 100 > usual * 105:
        return "above usual"
    return "about usual"


def _offer(product, price, low):
    return {"name": product.name, "basis": BASIS[product.kind], "archived": product.archived,
            "unit_cents": price, "target_cents": product.target_cents, "target_met": _target(product, price),
            "lowest_cents": low, "near_low": low is not None and price * 100 <= low * 105}


def check(database: Database, product: Product, price_cents: int, amount: str, unit: str,
          pack: int = 1, store: str | None = None) -> dict:
    product.require_unit(unit)
    size = pack_size(amount, unit, pack)
    price = price_cents / price_units(size, product.kind)
    history = database.history(product.id)
    summary = _summary(history)
    usual, low = summary["usual_cents"], summary["lowest_cents"]
    result = verdict(price, usual, low, max(row.unit_cents for row in history)) if history else "no history"
    return {**_offer(product, price, low), "store": store, "price_cents": price_cents,
            "quantity": amount, "unit": unit, "pack": pack, "base_quantity": size,
            "observations": len(history), "verdict": result, "usual_cents": usual,
            "vs_usual_percent": _percent(price, usual), "vs_lowest_percent": _percent(price, low),
            "best_store": summary["lowest_store"], "lowest_date": summary["lowest_date"]}


def deals(database: Database, include_archived=False, checked=None) -> list[dict]:
    results = []
    for product, history in _products(database, include_archived):
        if history:
            last = history[-1]
            offer = _offer(product, last.unit_cents, min(row.unit_cents for row in history))
            if offer["target_met"] or offer["near_low"]:
                results.append({**offer, "source": "last", "date": last.date.isoformat(), "store": last.store,
                                "price_cents": last.price_cents, "base_quantity": last.size})
    if checked and (include_archived or not checked["archived"]) and (checked["target_met"] or checked["near_low"]):
        results.append({**checked, "source": "check", "date": None})
    return results


def estimate(database: Database, include_archived=False) -> dict:
    items, missing = [], []
    store_costs = defaultdict(dict)
    labels = {}
    best_total = usual_total = Fraction(0)
    for product, history in _products(database, include_archived):
        item = database.shopping.get(product.id)
        if not item:
            continue
        if item.unit == "packs":
            size = quantity(item.quantity) * history[-1].size if history else None
        else:
            size = pack_size(item.quantity, item.unit)
        entry = {**record(item), "name": product.name, "archived": product.archived,
                 "base_quantity": size, "base_unit": BASE[product.kind], "basis": BASIS[product.kind],
                 "best_cents": None, "usual_cents": None, "best_store": None, "missing": not history}
        if not history:
            missing.append(product.name)
        else:
            units = price_units(size, product.kind)
            summary = _summary(history)
            best = units * summary["lowest_cents"]
            usual = units * summary["usual_cents"]
            best_total += best
            usual_total += usual
            entry.update(best_cents=rounded(best), usual_cents=rounded(usual), best_store=summary["lowest_store"])
            for key, rows in _by_store(history).items():
                labels.setdefault(key, rows[0].store)
                store_costs[key][product.name] = units * min(row.unit_cents for row in rows)
        items.append(entry)
    stores = []
    for key, costs in sorted(store_costs.items()):
        uncovered = [item["name"] for item in items if item["name"] not in costs]
        stores.append({"store": labels[key], "total_cents": rounded(sum(costs.values())),
                       "covered": len(costs), "missing": uncovered})
    return {"items": items, "missing": missing, "best_cents": rounded(best_total),
            "usual_cents": rounded(usual_total), "stores": stores}


def stats(database: Database, today: date, stale_days: int = 90) -> dict:
    categories = {}
    stale, changes = [], []
    savings = Fraction(0)
    for product, history in _products(database):
        category = categories.setdefault(product.category.casefold(), {
            "category": product.category, "products": 0, "observations": 0, "spent_cents": 0,
        })
        category["products"] += 1
        category["observations"] += len(history)
        category["spent_cents"] += sum(row.price_cents for row in history)
        if not product.archived and (not history or (today - history[-1].date).days >= stale_days):
            stale.append(product.name)
        usual = _usual(history)
        for row in history:
            if row.unit_cents < usual:
                savings += (usual - row.unit_cents) * price_units(row.size, product.kind)
        movement = trend(history, today)
        if movement["change_percent"]:
            changes.append({"name": product.name, "basis": BASIS[product.kind], **movement})
    rises = sorted((row for row in changes if row["change_percent"] > 0), key=lambda row: -row["change_percent"])
    falls = sorted((row for row in changes if row["change_percent"] < 0), key=lambda row: row["change_percent"])
    return {
        "products": len(database.products), "observations": len(database.observations),
        "stores": len({row.store.casefold() for row in database.observations.values()}),
        "spent_cents": sum(row.price_cents for row in database.observations.values()),
        "savings_cents": rounded(savings), "rises": rises, "falls": falls,
        "categories": [categories[key] for key in sorted(categories)], "stale_days": stale_days, "stale": stale,
    }
