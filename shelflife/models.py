"""Pantry items, consumption history and input validation."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal, localcontext


STATUSES = ("active", "used", "wasted")


def parse_date(value: str) -> date:
    if isinstance(value, str):
        try:
            parsed = date.fromisoformat(value)
            if parsed.isoformat() == value:
                return parsed
        except ValueError:
            pass
    raise ValueError("expected a valid YYYY-MM-DD date")


def text(value: str, label: str, optional: bool = False) -> str:
    if not isinstance(value, str) or not value.strip().isprintable() or (not optional and not value.strip()):
        raise ValueError(f"{label} must be {'non-empty, ' if not optional else ''}single-line text")
    return value.strip()


def nonnegative_int(value: str) -> int:
    if not re.fullmatch(r"[0-9]+", value):
        raise ValueError("expected a non-negative integer")
    return int(value)


def positive_int(value: str) -> int:
    number = nonnegative_int(value)
    if number < 1:
        raise ValueError("expected a positive integer")
    return number


def parse_decimal(value: str, label: str) -> Decimal:
    if not isinstance(value, str) or not re.fullmatch(r"(?:[0-9]+\.)?[0-9]+|\.[0-9]+", value):
        raise ValueError(f"{label} must be a non-negative decimal number")
    return Decimal(value)


def positive_quantity(value: str) -> Decimal:
    quantity = parse_decimal(value, "quantity")
    if not quantity:
        raise ValueError("quantity must be positive")
    return quantity


def decimal_text(value: Decimal | None) -> str | None:
    if value is None:
        return None
    result = format(value, "f")
    return result.rstrip("0").rstrip(".") if "." in result else result


def quantity_sum(values) -> Decimal:
    values = list(values)
    if not values:
        return Decimal(0)
    with localcontext() as context:
        whole = max(value.adjusted() for value in values)
        scale = min(value.as_tuple().exponent for value in values)
        context.prec = max(context.prec, whole - scale + 1 + len(str(len(values))))
        return sum(values, Decimal(0))


@dataclass(frozen=True)
class Event:
    date: date
    kind: str
    quantity: Decimal

    def __post_init__(self):
        if self.kind not in ("used", "wasted") or self.quantity <= 0:
            raise ValueError("expected a used or wasted event with positive quantity")

    def record(self) -> dict:
        return {"date": self.date.isoformat(), "kind": self.kind, "quantity": decimal_text(self.quantity)}


@dataclass(frozen=True)
class Item:
    id: int
    name: str
    added: date
    location: str = "pantry"
    category: str = ""
    quantity: Decimal = Decimal(1)
    unit: str = "pcs"
    expiry: date | None = None
    opened: date | None = None
    use_within_days: int | None = None
    price: Decimal | None = None
    low_threshold: Decimal | None = None
    note: str = ""
    history: tuple[Event, ...] = ()

    def __post_init__(self):
        if type(self.id) is not int or self.id < 1:
            raise ValueError("item id must be a positive integer")
        if self.quantity < 0 or (not self.quantity and not self.history):
            raise ValueError("quantity must be positive unless finished with a consumption history")
        if self.use_within_days is not None:
            if type(self.use_within_days) is not int or self.use_within_days < 1:
                raise ValueError("use_within_days must be a positive integer")
            if self.use_within_days > (date.max - (self.opened or date.min)).days:
                raise ValueError("use-within interval extends beyond the calendar")
        if not isinstance(self.note, str):
            raise ValueError("note must be text")
        self.note.encode("utf-8")

    @property
    def effective_expiry(self) -> date | None:
        if self.opened is None or self.use_within_days is None:
            return self.expiry
        after_opening = self.opened + timedelta(days=self.use_within_days)
        return min(self.expiry, after_opening) if self.expiry else after_opening

    @property
    def status(self) -> str:
        return "active" if self.quantity else self.history[-1].kind

    @property
    def original_quantity(self) -> Decimal:
        return quantity_sum([self.quantity, *(event.quantity for event in self.history)])

    def consume(self, kind: str, when: date, quantity: Decimal | None) -> Item:
        if not self.quantity:
            raise ValueError(f"item {self.id} is already finished")
        amount = self.quantity if quantity is None else quantity
        if amount > self.quantity:
            raise ValueError(f"quantity exceeds remaining stock for item {self.id}")
        event = Event(when, kind, amount)
        remaining = quantity_sum([self.quantity, amount.copy_negate()])
        return replace(self, quantity=remaining, history=(*self.history, event))

    def record(self) -> dict:
        return {
            "id": self.id, "name": self.name, "location": self.location, "category": self.category,
            "quantity": decimal_text(self.quantity), "unit": self.unit,
            "expiry": self.expiry.isoformat() if self.expiry else None,
            "opened": self.opened.isoformat() if self.opened else None,
            "use_within_days": self.use_within_days, "price": decimal_text(self.price),
            "low_threshold": decimal_text(self.low_threshold), "note": self.note,
            "added": self.added.isoformat(), "status": self.status,
            "history": [event.record() for event in self.history],
        }


def sample_items() -> list[Item]:
    added = date(2026, 12, 22)
    today = date(2026, 12, 28)
    return [
        Item(1, "Spinach", added, "fridge", "Produce", expiry=date(2026, 12, 27)),
        Item(2, "Milk", added, "fridge", "Dairy", Decimal(1000), "ml", date(2027, 1, 2),
             date(2026, 12, 25), 3, Decimal("3.50"), Decimal(250)).consume("used", today, Decimal(800)),
        Item(3, "Peas", added, "freezer", "Produce", Decimal(500), "g", date(2027, 1, 4)),
        Item(4, "Rice", added, quantity=Decimal(2), unit="kg", note="Top shelf"),
        Item(5, "Eggs", added, "fridge", quantity=Decimal(6), price=Decimal(3)).consume("used", today, None),
        Item(6, "Bread", added, price=Decimal("2.25")).consume("wasted", date(2026, 12, 26), None),
    ]
