"""Validated price book records and exact pack arithmetic."""

from __future__ import annotations

import re
from dataclasses import dataclass, fields
from datetime import date
from decimal import Context, Decimal, Inexact
from fractions import Fraction
from functools import cached_property


MAX_DIGITS = 50
BASE = {"weight": "g", "volume": "ml", "count": "each"}
BASIS = {"weight": "100g", "volume": "100ml", "count": "each"}
UNITS = {
    "g": ("weight", 1), "kg": ("weight", 1000),
    "oz": ("weight", Fraction("28.349523125")), "lb": ("weight", Fraction("453.59237")),
    "ml": ("volume", 1), "l": ("volume", 1000), "fl-oz": ("volume", Fraction("29.5735295625")),
    "each": ("count", 1), "count": ("count", 1),
}


def parse_date(value: str) -> date:
    if isinstance(value, str):
        try:
            parsed = date.fromisoformat(value)
            if parsed.isoformat() == value:
                return parsed
        except ValueError:
            pass
    raise ValueError("expected a valid YYYY-MM-DD date")


def positive_int(value: str) -> int:
    if isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) <= MAX_DIGITS:
        number = int(value)
        if number > 0:
            return number
    raise ValueError(f"expected a positive integer of at most {MAX_DIGITS} digits")


def cents(value: str) -> int:
    if isinstance(value, str) and re.fullmatch(r"[0-9]+(?:\.[0-9]{1,2})?", value):
        whole, _, fraction = value.partition(".")
        if len(whole) > MAX_DIGITS - 2:
            raise ValueError(f"price must have at most {MAX_DIGITS - 2} digits before the decimal point")
        amount = int(whole) * 100 + int(fraction.ljust(2, "0"))
        if amount > 0:
            return amount
    raise ValueError("expected a positive price like 3.49 (at most two decimal places)")


def validate_integer(value, name):
    if type(value) is not int or not 0 < value < 10**MAX_DIGITS:
        raise ValueError(f"{name} must be a positive integer of at most {MAX_DIGITS} digits")


def _text(value, name, required=False):
    if not isinstance(value, str) or not value.isprintable() or value != value.strip() or (required and not value):
        qualifier = "non-empty, " if required else ""
        raise ValueError(f"{name} must be {qualifier}trimmed single-line text")


def _notes(value):
    if not isinstance(value, str) or any(not char.isprintable() and char not in "\r\n\t" for char in value):
        raise ValueError("notes must be text without controls other than tabs and line breaks")


def quantity(value: str) -> Fraction:
    if isinstance(value, str) and re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value):
        if len(value.replace(".", "")) > MAX_DIGITS:
            raise ValueError(f"quantity must have at most {MAX_DIGITS} digits")
        amount = Fraction(Decimal(value))
        if amount > 0:
            return amount
    raise ValueError("expected a positive quantity like 500 or 1.25")


def pack_size(value: str, unit: str, pack: int = 1) -> Fraction:
    if not isinstance(unit, str) or unit not in UNITS:
        raise ValueError(f"unknown unit {unit!r}; expected one of {', '.join(UNITS)}")
    validate_integer(pack, "pack multiplier")
    kind, factor = UNITS[unit]
    amount = quantity(value)
    if kind == "count" and amount.denominator != 1:
        raise ValueError("count must be a whole number")
    return amount * factor * pack


def price_units(size: Fraction, kind: str) -> Fraction:
    return Fraction(size, 1 if kind == "count" else 100)


def exact(value: Fraction) -> str:
    """Render a finite decimal exactly, or keep the integer ratio if it repeats."""
    context = Context(prec=value.numerator.bit_length() + value.denominator.bit_length() + 1)
    result = context.divide(value.numerator, value.denominator)
    return str(value) if context.flags[Inexact] else format(result, "f")


def rounded(value: Fraction) -> int:
    return (2 * value.numerator + value.denominator) // (2 * value.denominator)


def money(amount: int | None) -> str:
    return "-" if amount is None else f"${amount // 100}.{amount % 100:02d}"


def unit_money(value: Fraction | None) -> str:
    if value is None:
        return "-"
    scaled = rounded(value * 100)
    if not scaled:
        return "<$0.0001"
    return money(scaled // 100) + f"{scaled % 100:02d}".rstrip("0")


def record(item) -> dict:
    result = {}
    for field in fields(item):
        value = getattr(item, field.name)
        result[field.name] = value.isoformat() if isinstance(value, date) else value
    return result


@dataclass(frozen=True)
class Product:
    id: int
    name: str
    kind: str
    brand: str = ""
    category: str = ""
    target_cents: int | None = None
    notes: str = ""
    archived: bool = False

    def __post_init__(self):
        validate_integer(self.id, "product id")
        _text(self.name, "product name", required=True)
        if not isinstance(self.kind, str) or self.kind not in BASE:
            raise ValueError("kind must be weight, volume or count")
        _text(self.brand, "brand")
        _text(self.category, "category")
        if self.target_cents is not None:
            validate_integer(self.target_cents, "target price in cents")
        _notes(self.notes)
        if type(self.archived) is not bool:
            raise ValueError("archived must be a boolean")

    def require_unit(self, unit: str):
        if unit not in UNITS or UNITS[unit][0] != self.kind:
            raise ValueError(f"unit {unit!r} does not match {self.name!r} ({self.kind})")


@dataclass(frozen=True)
class Observation:
    id: int
    product_id: int
    store: str
    date: date
    price_cents: int
    quantity: str
    unit: str
    pack: int = 1
    promo: bool = False
    note: str = ""

    def __post_init__(self):
        validate_integer(self.id, "observation id")
        validate_integer(self.product_id, "product id")
        _text(self.store, "store", required=True)
        if type(self.date) is not date:
            raise ValueError("expected an observation date")
        validate_integer(self.price_cents, "pack price in cents")
        pack_size(self.quantity, self.unit, self.pack)
        if type(self.promo) is not bool:
            raise ValueError("promo must be a boolean")
        _notes(self.note)

    @cached_property
    def size(self) -> Fraction:
        return pack_size(self.quantity, self.unit, self.pack)

    @cached_property
    def unit_cents(self) -> Fraction:
        return self.price_cents / price_units(self.size, UNITS[self.unit][0])

    @property
    def order(self):
        return self.date, self.id


@dataclass(frozen=True)
class ShoppingItem:
    product_id: int
    quantity: str
    unit: str

    def __post_init__(self):
        validate_integer(self.product_id, "product id")
        if self.unit == "packs":
            if quantity(self.quantity).denominator != 1:
                raise ValueError("packs must be a whole number")
        else:
            pack_size(self.quantity, self.unit)


def warnings(entry: Observation, history: list[Observation]) -> list[str]:
    previous = max((row for row in history if row.order < entry.order), key=lambda row: row.order, default=None)
    if (previous and entry.price_cents * 100 <= previous.price_cents * 105
            and entry.unit_cents > previous.unit_cents and all(row.size != entry.size for row in history)):
        kind = UNITS[entry.unit][0]
        old, new = unit_money(previous.unit_cents), unit_money(entry.unit_cents)
        if old == new:
            change = f"unit price increased (both display as {new} per {BASIS[kind]})"
        else:
            change = f"unit price rose from {old} to {new} per {BASIS[kind]}"
        return [f"Possible shrinkflation: new size {exact(entry.size)} {BASE[kind]} vs "
                f"{exact(previous.size)} {BASE[kind]} on {previous.date}; {change}."]
    return []
