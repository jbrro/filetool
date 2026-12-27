"""Monthly expense budgets and reports."""

import calendar
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from .dates import parse_date
from .models import account_name
from .money import add_amounts, format_amount, parse_amount, parse_currency


def parse_month(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}", value):
        raise ValueError("expected a month in YYYY-MM format")
    try:
        date.fromisoformat(value + "-01")
    except ValueError as error:
        raise ValueError("expected a valid month in YYYY-MM format") from error
    return value


@dataclass(frozen=True)
class Budget:
    month: str
    account: str
    amount: Decimal
    currency: str = "USD"
    carryover: bool = False

    def __post_init__(self):
        object.__setattr__(self, "month", parse_month(self.month))
        object.__setattr__(self, "account", account_name(self.account))
        object.__setattr__(self, "amount", parse_amount(self.amount))
        if self.amount < 0:
            raise ValueError("budget amount cannot be negative")
        object.__setattr__(self, "currency", parse_currency(self.currency))
        if not isinstance(self.carryover, bool):
            raise ValueError("carryover must be a boolean")

    def to_dict(self) -> dict:
        return {
            "month": self.month,
            "account": self.account,
            "amount": format_amount(self.amount),
            "currency": self.currency,
            "carryover": self.carryover,
        }

    @classmethod
    def from_dict(cls, row):
        if not isinstance(row, dict) or set(row) != {"month", "account", "amount", "currency", "carryover"}:
            raise ValueError("invalid budget fields")
        return cls(**row)


def month_bounds(month: str):
    month = parse_month(month)
    year, number = (int(part) for part in month.split("-"))
    return date(year, number, 1), date(year, number, calendar.monthrange(year, number)[1])


def actual(ledger, account: str, month: str, currency: str = "USD") -> Decimal:
    start, end = month_bounds(month)
    total = Decimal(0)
    for transaction in ledger.list_transactions(start=start, end=end, account=account):
        for posting in transaction.postings:
            if posting.currency == parse_currency(currency) and (
                posting.account == account or posting.account.startswith(account + ":")
            ):
                total = add_amounts(total, posting.amount)
    return total


def _carry_in(ledger, account: str, currency: str, month: str) -> Decimal:
    prior = sorted(
        (item for item in ledger.budgets
         if item.account == account and item.currency == currency and item.month < month),
        key=lambda item: item.month,
    )
    carried = Decimal(0)
    for item in prior:
        spent = actual(ledger, account, item.month, currency)
        remaining = add_amounts(add_amounts(item.amount, carried), -spent)
        carried = remaining if item.carryover else Decimal(0)
    return carried


def report(ledger, month: str) -> list[dict]:
    month = parse_month(month)
    rows = []
    for item in sorted((item for item in ledger.budgets if item.month == month),
                       key=lambda value: (value.account, value.currency)):
        carry = _carry_in(ledger, item.account, item.currency, month) if item.carryover else Decimal(0)
        budget = add_amounts(item.amount, carry)
        spent = actual(ledger, item.account, month, item.currency)
        remaining = add_amounts(budget, -spent)
        percent = Decimal(0) if not budget else spent * Decimal(100) / budget
        rows.append({
            "month": month,
            "account": item.account,
            "currency": item.currency,
            "budget": budget,
            "base_budget": item.amount,
            "carryover": carry,
            "actual": spent,
            "remaining": remaining,
            "percent": percent,
            "over_budget": remaining < 0,
        })
    return rows


def report_dicts(ledger, month: str) -> list[dict]:
    result = []
    for row in report(ledger, month):
        result.append({
            **row,
            **{key: format_amount(row[key]) for key in
               ("budget", "base_budget", "carryover", "actual", "remaining")},
            "percent": format_amount(row["percent"]),
        })
    return result


def set_budget(ledger, month, account, amount, currency="USD", carryover=False):
    item = Budget(month, account, amount, currency, carryover)
    registered = ledger._accounts.get(item.account)
    if registered is None:
        raise ValueError(f"unknown account: {item.account}")
    if registered.type != "expense":
        raise ValueError(f"budget account must be an expense account: {item.account}")
    ledger.budgets = [old for old in ledger.budgets
                      if not (old.month == item.month and old.account == item.account
                              and old.currency == item.currency)]
    ledger.budgets.append(item)
    return item
