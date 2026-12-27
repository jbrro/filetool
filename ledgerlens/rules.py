"""Payee-based import rules."""

import re
from dataclasses import dataclass, field
from uuid import uuid4

from .models import account_name


@dataclass(frozen=True)
class Rule:
    pattern: str
    category_account: str
    tags: tuple[str, ...] = ()
    id: str = field(default_factory=lambda: uuid4().hex[:12])

    def __post_init__(self):
        if not isinstance(self.pattern, str) or not self.pattern:
            raise ValueError("rule pattern cannot be empty")
        try:
            re.compile(self.pattern)
        except re.error as error:
            raise ValueError(f"invalid rule regex: {error}") from error
        object.__setattr__(self, "category_account", account_name(self.category_account))
        if not isinstance(self.tags, (list, tuple)):
            raise ValueError("rule tags must be a list of strings")
        object.__setattr__(self, "tags", tuple(dict.fromkeys(self.tags)))
        if not isinstance(self.id, str) or not self.id.strip():
            raise ValueError("rule ID cannot be empty")

    def matches(self, payee: str) -> bool:
        return re.search(self.pattern, payee) is not None

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "pattern": self.pattern,
            "category_account": self.category_account,
            "tags": list(self.tags),
        }

    @classmethod
    def from_dict(cls, row):
        if not isinstance(row, dict) or set(row) != {"id", "pattern", "category_account", "tags"}:
            raise ValueError("invalid rule fields")
        return cls(row["pattern"], row["category_account"], row["tags"], row["id"])


def matching_rule(rules, payee: str):
    for rule in rules:
        if rule.matches(payee):
            return rule
    return None


def apply_rule(rules, payee: str, default_account: str, tags=()):
    rule = matching_rule(rules, payee)
    if rule is None:
        return default_account, tuple(dict.fromkeys(tags))
    return rule.category_account, tuple(dict.fromkeys((*tags, *rule.tags)))


def add_rule(ledger, pattern, category_account, tags=()):
    account = account_name(category_account)
    if account not in {item.name for item in ledger.list_accounts(include_closed=True)}:
        raise ValueError(f"unknown account: {account}")
    rule = Rule(pattern, account, tags)
    ledger.rules.append(rule)
    return rule


def remove_rule(ledger, identifier):
    for index, rule in enumerate(ledger.rules):
        if rule.id == identifier:
            return ledger.rules.pop(index)
    raise ValueError(f"unknown rule: {identifier}")
