"""Validated gift records, calendar rules and status transitions."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, fields, replace
from datetime import date


LIVE = ("idea", "shortlisted", "bought", "wrapped")
STATUSES = (*LIVE, "given", "dropped")


def parse_date(value: str) -> date:
    if isinstance(value, str):
        try:
            parsed = date.fromisoformat(value)
            if parsed.isoformat() == value:
                return parsed
        except ValueError:
            pass
    raise ValueError("expected a valid YYYY-MM-DD date")


def calendar_date(value: str) -> date:
    try:
        return parse_date(f"2000-{value}" if isinstance(value, str) and len(value) == 5 else value)
    except ValueError as error:
        raise ValueError("expected a valid MM-DD or YYYY-MM-DD date") from error


def number(value: str) -> int:
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        return int(value)
    raise ValueError("expected a nonnegative integer")


def positive_int(value: str) -> int:
    result = number(value)
    if not result:
        raise ValueError("expected a positive integer")
    return result


def cents(value: str) -> int:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]+(?:\.[0-9]{1,2})?", value):
        raise ValueError("expected a nonnegative amount like 29.99")
    whole, _, fraction = value.partition(".")
    return int(whole) * 100 + int(fraction.ljust(2, "0"))


def money(amount: int | None) -> str:
    return "-" if amount is None else f"${amount // 100}.{amount % 100:02d}"


def _integer(value, name, minimum=0):
    if type(value) is not int or value < minimum:
        raise ValueError(f"{name} must be an integer >= {minimum}")


def _budget(value):
    if value is not None:
        _integer(value, "budget in cents")


def _text(value, name, required=False):
    if not isinstance(value, str) or not value.isprintable() or value.strip() != value or (required and not value):
        qualifier = "non-empty, " if required else ""
        raise ValueError(f"{name} must be {qualifier}trimmed single-line text")


def _notes(value):
    if not isinstance(value, str) or any(not char.isprintable() and char not in "\r\n\t" for char in value):
        raise ValueError("notes must be text without controls other than tabs and line breaks")


def record(item) -> dict:
    result = {}
    for field in fields(item):
        value = getattr(item, field.name)
        result[field.name] = value.isoformat() if isinstance(value, date) else value
    return result


@dataclass(frozen=True)
class Occasion:
    person_id: int
    label: str
    when: str
    lead: int = 14
    budget_cents: int | None = None

    def __post_init__(self):
        _integer(self.person_id, "person id", 1)
        _text(self.label, "occasion label", required=True)
        scheduled = calendar_date(self.when)
        _integer(self.lead, "lead days")
        if self.lead >= (scheduled if len(self.when) == 10 else date.max).toordinal():
            raise ValueError("lead days exceed the calendar range")
        _budget(self.budget_cents)

    @property
    def key(self):
        return self.person_id, self.label.casefold()

    def dates(self, today: date, days: int | None = None):
        scheduled = calendar_date(self.when)
        if len(self.when) == 10:
            if scheduled >= today and (days is None or (scheduled - today).days < days):
                yield scheduled
            return
        for year in range(today.year, date.max.year + 1):
            try:
                observed = scheduled.replace(year=year)
            except ValueError:
                observed = date(year, 2, 28)
            if observed < today:
                continue
            if days is not None and (observed - today).days >= days:
                break
            yield observed

    def buy_by(self, observed: date) -> date:
        if observed.toordinal() <= self.lead:
            raise ValueError("buy-by date would be earlier than 0001-01-01")
        return date.fromordinal(observed.toordinal() - self.lead)


@dataclass(frozen=True)
class Person:
    id: int
    name: str
    relationship: str = ""
    birthday: str = ""
    notes: str = ""
    budget_cents: int | None = None
    birthday_lead: int = 14
    birthday_budget_cents: int | None = None
    archived: bool = False

    def __post_init__(self):
        _integer(self.id, "person id", 1)
        _text(self.name, "name", required=True)
        _text(self.relationship, "relationship")
        _notes(self.notes)
        _budget(self.budget_cents)
        _integer(self.birthday_lead, "birthday lead days")
        if self.birthday != "":
            calendar_date(self.birthday)
            self.birthday_occasion()
        elif self.birthday_lead != 14 or self.birthday_budget_cents is not None:
            raise ValueError("set a birthday before setting a birthday lead or budget")
        if type(self.archived) is not bool:
            raise ValueError("archived must be a boolean")

    def birthday_occasion(self) -> Occasion:
        return Occasion(self.id, "birthday", self.birthday[-5:], self.birthday_lead, self.birthday_budget_cents)


@dataclass(frozen=True)
class Gift:
    idea_id: int
    given_on: date
    occasion: str
    actual_cents: int

    def __post_init__(self):
        _integer(self.idea_id, "idea id", 1)
        if type(self.given_on) is not date:
            raise ValueError("given_on must be a date")
        _text(self.occasion, "occasion", required=True)
        _integer(self.actual_cents, "actual price in cents")


@dataclass(frozen=True)
class Idea:
    id: int
    person_id: int
    title: str
    estimate_cents: int | None = None
    source: str = ""
    why: str = ""
    detail: str = ""
    occasion: str = ""
    status: str = "idea"
    bought_on: date | None = None
    paid_cents: int | None = None
    hiding: str = ""

    def __post_init__(self):
        _integer(self.id, "idea id", 1)
        _integer(self.person_id, "person id", 1)
        _text(self.title, "title", required=True)
        _text(self.source, "source")
        _notes(self.why)
        _text(self.detail, "detail")
        _text(self.occasion, "occasion")
        _text(self.hiding, "hiding place")
        if self.estimate_cents is not None:
            _integer(self.estimate_cents, "estimate in cents")
        if self.status not in STATUSES:
            raise ValueError(f"unknown status {self.status!r}")
        if self.bought_on is not None:
            if type(self.bought_on) is not date or self.status in ("idea", "shortlisted"):
                raise ValueError("invalid bought_on date or status")
            _integer(self.paid_cents, "paid price in cents")
        elif self.status in ("bought", "wrapped") or self.paid_cents is not None or self.hiding:
            raise ValueError("purchase details require a purchase date and price")

    def advance(self, status: str, today: date, *, price=None, hiding=None, occasion=None,
                when=None) -> tuple[Idea, Gift | None]:
        if status not in STATUSES:
            raise ValueError(f"unknown status {status!r}")
        if self.status not in LIVE or STATUSES.index(status) <= STATUSES.index(self.status):
            raise ValueError(f"cannot move idea {self.id} from {self.status} to {status}")
        if status in ("shortlisted", "dropped"):
            if any(value is not None for value in (price, hiding, occasion, when)):
                raise ValueError(f"{status} does not take purchase or gift details")
            return replace(self, status=status), None
        if when is not None and when > today:
            raise ValueError(f"{status} date cannot be in the future")
        amount = price if price is not None else self.paid_cents
        if amount is None:
            raise ValueError(f"{status} requires --price when no purchase price is recorded")
        label = self.occasion if occasion is None else occasion
        if status == "given":
            if hiding is not None:
                raise ValueError("--hide is only for bought or wrapped")
            if self.bought_on and (when or today) < self.bought_on:
                raise ValueError("given date cannot be before purchase")
            gift = Gift(self.id, when or today, label or "other", amount)
            return replace(self, status=status), gift
        if self.bought_on and when is not None:
            raise ValueError("purchase date already recorded; omit --date")
        return replace(self, status=status, paid_cents=amount, bought_on=self.bought_on or when or today,
                       hiding=self.hiding if hiding is None else hiding, occasion=label), None


def similar_title(first: str, second: str) -> bool:
    def tokens(title):
        folded = unicodedata.normalize("NFKC", title).casefold()
        return re.findall(r"[^\W_]+", folded) or [folded]

    left, right = tokens(first), tokens(second)
    if "".join(left) == "".join(right):
        return True
    common = len(set(left) & set(right))
    return common >= 2 and 3 * common >= 2 * len(set(left) | set(right))
