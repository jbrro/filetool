"""Signed decimal amounts and three-letter currency codes."""

import re
from decimal import Decimal, localcontext


def parse_amount(value: str | int | Decimal) -> Decimal:
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("amount must be finite")
        return value
    if type(value) is int:
        return Decimal(value)
    if not isinstance(value, str) or not re.fullmatch(
        r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)", value.strip()
    ):
        raise ValueError("expected a decimal amount, e.g. -12.50")
    return Decimal(value.strip())


def format_amount(value: str | int | Decimal) -> str:
    amount = parse_amount(value)
    if not amount:
        return "0.00"
    whole, _, fraction = format(amount, "f").partition(".")
    return f"{whole}.{fraction.rstrip('0').ljust(2, '0')}"


def parse_currency(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z]{3}", value.strip()):
        raise ValueError("currency must be three ASCII letters, e.g. USD")
    return value.strip().upper()


def add_amounts(left: Decimal, right: Decimal) -> Decimal:
    """Allow every aligned digit plus a carry, regardless of context precision."""
    with localcontext() as context:
        highest = max(left.adjusted(), right.adjusted())
        lowest = min(left.as_tuple().exponent, right.as_tuple().exponent)
        significant = max(len(left.as_tuple().digits), len(right.as_tuple().digits), 1)
        context.prec = max(highest - lowest + 1, significant) + 2
        return left + right
