"""Recurring transaction schedules."""

from dataclasses import dataclass, field, replace
import calendar
from datetime import date, timedelta
from decimal import Decimal
from uuid import uuid4

from .dates import add_months, parse_date
from .models import STATUSES, account_name
from .money import format_amount, parse_amount, parse_currency


SCHEDULES = ("weekly", "monthly", "yearly")


@dataclass(frozen=True)
class Recurring:
    start_date: date
    schedule: str
    source: str
    destination: str
    amount: Decimal
    currency: str = "USD"
    payee: str = ""
    memo: str = ""
    tags: tuple[str, ...] = ()
    status: str = "cleared"
    end_date: date | None = None
    count: int | None = None
    id: str = field(default_factory=lambda: uuid4().hex[:12])
    generated: tuple[str, ...] = ()

    def __post_init__(self):
        object.__setattr__(self, "start_date", parse_date(self.start_date))
        if self.schedule not in SCHEDULES:
            raise ValueError(f"invalid recurring schedule: {self.schedule}")
        object.__setattr__(self, "source", account_name(self.source))
        object.__setattr__(self, "destination", account_name(self.destination))
        object.__setattr__(self, "amount", parse_amount(self.amount))
        if self.amount <= 0:
            raise ValueError("recurring amount must be positive")
        object.__setattr__(self, "currency", parse_currency(self.currency))
        if not isinstance(self.payee, str) or not isinstance(self.memo, str):
            raise ValueError("recurring payee and memo must be text")
        if not isinstance(self.tags, (list, tuple)):
            raise ValueError("recurring tags must be a list of strings")
        object.__setattr__(self, "tags", tuple(dict.fromkeys(self.tags)))
        if self.status not in STATUSES:
            raise ValueError(f"invalid recurring status: {self.status}")
        if self.end_date is not None:
            object.__setattr__(self, "end_date", parse_date(self.end_date))
            if self.end_date < self.start_date:
                raise ValueError("recurring end date cannot precede start date")
        if self.count is not None and (type(self.count) is not int or self.count < 1):
            raise ValueError("recurring count must be a positive integer")
        if not isinstance(self.generated, (list, tuple)):
            raise ValueError("generated dates must be a list")
        generated = tuple(parse_date(value).isoformat() for value in self.generated)
        object.__setattr__(self, "generated", tuple(dict.fromkeys(generated)))

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "start_date": self.start_date.isoformat(),
            "schedule": self.schedule,
            "source": self.source,
            "destination": self.destination,
            "amount": format_amount(self.amount),
            "currency": self.currency,
            "payee": self.payee,
            "memo": self.memo,
            "tags": list(self.tags),
            "status": self.status,
            "end_date": self.end_date.isoformat() if self.end_date else None,
            "count": self.count,
            "generated": list(self.generated),
        }

    @classmethod
    def from_dict(cls, row):
        required = {"id", "start_date", "schedule", "source", "destination", "amount", "currency",
                    "payee", "memo", "tags", "status", "end_date", "count", "generated"}
        if not isinstance(row, dict) or set(row) != required:
            raise ValueError("invalid recurring fields")
        return cls(**row)

    def dates_until(self, until: date) -> list[date]:
        until = parse_date(until)
        if until < self.start_date:
            return []
        anchor_day = self.start_date.day
        if self.start_date.day == calendar.monthrange(self.start_date.year, self.start_date.month)[1]:
            anchor_day = 31
        result = []
        index = 0
        while True:
            if self.schedule == "weekly":
                occurrence = self.start_date + timedelta(days=7 * index)
            else:
                step = index if self.schedule == "monthly" else index * 12
                occurrence = add_months(self.start_date, step, anchor_day=anchor_day)
            if occurrence > until:
                break
            if self.end_date is not None and occurrence > self.end_date:
                break
            if self.count is not None and index >= self.count:
                break
            result.append(occurrence)
            index += 1
        return result


def add_recurring(ledger, **values):
    item = Recurring(**values)
    account_names = {account.name for account in ledger.list_accounts(include_closed=True)}
    for name in (item.source, item.destination):
        if name not in account_names:
            raise ValueError(f"unknown account: {name}")
        if ledger._accounts[name].closed:
            raise ValueError(f"closed account: {name}")
    ledger.recurring.append(item)
    return item


def remove_recurring(ledger, identifier):
    for index, item in enumerate(ledger.recurring):
        if item.id == identifier:
            return ledger.recurring.pop(index)
    raise ValueError(f"unknown recurring entry: {identifier}")


def upcoming(ledger, until: date):
    rows = []
    for item in ledger.recurring:
        for occurrence in item.dates_until(until):
            if occurrence.isoformat() not in item.generated:
                rows.append((occurrence, item))
    return sorted(rows, key=lambda row: (row[0], row[1].id))


def generate(ledger, until: date):
    created = []
    updated = []
    for item in ledger.recurring:
        generated = list(item.generated)
        for occurrence in item.dates_until(until):
            marker = occurrence.isoformat()
            if marker in generated:
                continue
            tag = f"recurring:{item.id}"
            existing = any(
                transaction.date == occurrence and tag in transaction.tags
                for transaction in ledger.list_transactions(include_voided=True)
            )
            if not existing:
                transaction = ledger.transfer(
                    occurrence, item.source, item.destination, item.amount, item.currency,
                    payee=item.payee, memo=item.memo,
                    tags=tuple(dict.fromkeys((*item.tags, "recurring", tag))), status=item.status,
                )
                created.append(transaction)
            generated.append(marker)
        changed = replace(item, generated=tuple(generated))
        updated.append(changed)
    ledger.recurring = updated
    return created
