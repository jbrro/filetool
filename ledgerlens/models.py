"""Immutable accounts, postings, and balanced transactions."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from uuid import uuid4

from .dates import parse_date
from .money import add_amounts, format_amount, parse_amount, parse_currency

ACCOUNT_TYPES = ("asset", "liability", "income", "expense", "equity")
STATUSES = ("cleared", "pending")


def _text(value: str, label: str, *, optional: bool = False) -> str:
    if not isinstance(value, str) or not value.isprintable():
        raise ValueError(f"{label} must be text without control characters")
    value = value.strip()
    if not value and not optional:
        raise ValueError(f"{label} cannot be empty")
    return value


def account_name(value: str) -> str:
    name = _text(value, "account name")
    if any(not part or part != part.strip() for part in name.split(":")):
        raise ValueError("expected colon-separated account names, e.g. Assets:Checking")
    return name


@dataclass(frozen=True)
class Account:
    name: str
    type: str
    closed: bool = False

    def __post_init__(self):
        object.__setattr__(self, "name", account_name(self.name))
        if self.type not in ACCOUNT_TYPES:
            raise ValueError(f"invalid account type: {self.type}")
        if not isinstance(self.closed, bool):
            raise ValueError("closed must be a boolean")

    def to_dict(self) -> dict:
        return {"name": self.name, "type": self.type, "closed": self.closed}


@dataclass(frozen=True)
class Posting:
    account: str
    amount: Decimal
    currency: str = "USD"

    def __post_init__(self):
        object.__setattr__(self, "account", account_name(self.account))
        object.__setattr__(self, "amount", parse_amount(self.amount))
        object.__setattr__(self, "currency", parse_currency(self.currency))
        if not self.amount:
            raise ValueError("posting amount cannot be zero")

    def to_dict(self) -> dict:
        return {
            "account": self.account,
            "amount": format_amount(self.amount),
            "currency": self.currency,
        }


@dataclass(frozen=True)
class Transaction:
    date: date
    postings: tuple[Posting, ...]
    payee: str = ""
    memo: str = ""
    tags: tuple[str, ...] = ()
    status: str = "cleared"
    id: str = field(default_factory=lambda: uuid4().hex[:12])
    voided: bool = False

    def __post_init__(self):
        object.__setattr__(self, "date", parse_date(self.date))
        object.__setattr__(self, "id", _text(self.id, "transaction ID"))
        object.__setattr__(self, "payee", _text(self.payee, "payee", optional=True))
        object.__setattr__(self, "memo", _text(self.memo, "memo", optional=True))
        if not isinstance(self.tags, (list, tuple)):
            raise ValueError("tags must be a list of strings")
        tags = dict.fromkeys(_text(tag, "tag") for tag in self.tags)
        object.__setattr__(self, "tags", tuple(tags))
        if self.status not in STATUSES:
            raise ValueError(f"invalid transaction status: {self.status}")
        if not isinstance(self.voided, bool):
            raise ValueError("voided must be a boolean")
        if not isinstance(self.postings, (list, tuple)) or len(self.postings) < 2:
            raise ValueError("a transaction needs at least two postings")
        object.__setattr__(self, "postings", tuple(self.postings))
        totals = {}
        for posting in self.postings:
            if not isinstance(posting, Posting):
                raise ValueError("expected a Posting")
            previous = totals.get(posting.currency, Decimal(0))
            totals[posting.currency] = add_amounts(previous, posting.amount)
        for currency, total in totals.items():
            if total:
                raise ValueError(f"postings do not balance in {currency}: {format_amount(total)}")

    def validate_accounts(self, accounts: Mapping[str, Account], *, historical=False):
        for posting in self.postings:
            account = accounts.get(posting.account)
            if account is None:
                raise ValueError(f"unknown account: {posting.account}")
            if account.closed and not historical:
                raise ValueError(f"closed account: {posting.account}")

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "date": self.date.isoformat(),
            "postings": [posting.to_dict() for posting in self.postings],
            "payee": self.payee,
            "memo": self.memo,
            "tags": list(self.tags),
            "status": self.status,
            "voided": self.voided,
        }
