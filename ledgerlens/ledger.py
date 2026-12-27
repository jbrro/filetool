"""Account and transaction operations, independent of file storage."""

from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal

from .dates import parse_date
from .models import ACCOUNT_TYPES, STATUSES, Account, Posting, Transaction, account_name
from .money import add_amounts, parse_amount, parse_currency


@dataclass(frozen=True)
class RegisterEntry:
    transaction: Transaction
    currency: str
    amount: Decimal
    balance: Decimal


def _date_range(start, end):
    start = parse_date(start) if start is not None else date.min
    end = parse_date(end) if end is not None else date.max
    if start > end:
        raise ValueError("start date must not be after end date")
    return start, end


def _accumulate(totals, currency, amount):
    totals[currency] = add_amounts(totals.get(currency, Decimal(0)), amount)


class Ledger:
    def __init__(
        self,
        accounts: Iterable[Account] = (),
        transactions: Iterable[Transaction] = (),
    ):
        self._accounts = {}
        self._transactions = {}
        self.rules = []
        self.budgets = []
        self.recurring = []
        self.import_hashes = set()
        for account in accounts:
            self._insert_account(account)
        for transaction in transactions:
            self._insert_transaction(transaction, historical=True)

    def _insert_account(self, account):
        if account.name in self._accounts:
            raise ValueError(f"duplicate account: {account.name}")
        self._accounts[account.name] = account
        return account

    def add_account(self, name: str, account_type: str) -> Account:
        return self._insert_account(Account(name, account_type))

    def close_account(self, name: str) -> Account:
        name = account_name(name)
        if name not in self._accounts:
            raise ValueError(f"unknown account: {name}")
        if self._accounts[name].closed:
            raise ValueError(f"account already closed: {name}")
        closed = replace(self._accounts[name], closed=True)
        self._accounts[name] = closed
        return closed

    def list_accounts(self, *, include_closed=False, account_type=None) -> list[Account]:
        if account_type is not None and account_type not in ACCOUNT_TYPES:
            raise ValueError(f"invalid account type: {account_type}")
        return [
            account for name, account in sorted(self._accounts.items())
            if (include_closed or not account.closed)
            and (account_type is None or account.type == account_type)
        ]

    def _insert_transaction(self, transaction, *, historical):
        if transaction.id in self._transactions:
            raise ValueError(f"duplicate transaction ID: {transaction.id}")
        transaction.validate_accounts(self._accounts, historical=historical)
        self._transactions[transaction.id] = transaction
        return transaction

    def add_transaction(self, transaction: Transaction) -> Transaction:
        if transaction.voided:
            raise ValueError("cannot add a voided transaction")
        return self._insert_transaction(transaction, historical=False)

    def transfer(self, date, source, destination, amount, currency="USD", **details) -> Transaction:
        amount = parse_amount(amount)
        if amount <= 0:
            raise ValueError("transfer amount must be positive")
        postings = (
            Posting(source, amount.copy_negate(), currency),
            Posting(destination, amount, currency),
        )
        return self.add_transaction(Transaction(date, postings, **details))

    def get_transaction(self, transaction_id: str) -> Transaction:
        if transaction_id not in self._transactions:
            raise ValueError(f"unknown transaction: {transaction_id}")
        return self._transactions[transaction_id]

    def void_transaction(self, transaction_id: str) -> Transaction:
        transaction = self.get_transaction(transaction_id)
        if transaction.voided:
            raise ValueError(f"transaction already voided: {transaction_id}")
        voided = replace(transaction, voided=True)
        self._transactions[transaction_id] = voided
        return voided

    def clear_transaction(self, transaction_id: str) -> Transaction:
        transaction = self.get_transaction(transaction_id)
        if transaction.voided:
            raise ValueError(f"cannot clear voided transaction: {transaction_id}")
        if transaction.status == "cleared":
            return transaction
        cleared = replace(transaction, status="cleared")
        self._transactions[transaction_id] = cleared
        return cleared

    def _scope(self, account, include_children):
        if account is None:
            return self._accounts.keys()
        name = account_name(account)
        matches = {
            candidate for candidate in self._accounts
            if candidate == name or (include_children and candidate.startswith(name + ":"))
        }
        if not matches:
            raise ValueError(f"unknown account: {name}")
        return matches

    def list_transactions(
        self, *, start=None, end=None, account=None, include_children=True,
        payee=None, tag=None, status=None, currency=None, include_voided=False,
    ) -> list[Transaction]:
        start, end = _date_range(start, end)
        if status is not None and status not in STATUSES:
            raise ValueError(f"invalid transaction status: {status}")
        if currency is not None:
            currency = parse_currency(currency)
        scope = self._scope(account, include_children)
        matches = []
        for transaction in self._transactions.values():
            if transaction.voided and not include_voided:
                continue
            if not start <= transaction.date <= end:
                continue
            if status is not None and status != transaction.status:
                continue
            if payee is not None and payee.casefold() not in transaction.payee.casefold():
                continue
            if tag is not None and tag not in transaction.tags:
                continue
            if any(
                posting.account in scope and (currency is None or posting.currency == currency)
                for posting in transaction.postings
            ):
                matches.append(transaction)
        return sorted(matches, key=lambda item: item.date)

    def balances(
        self, account=None, *, include_children=True, as_of=None, status=None, currency=None,
    ) -> dict[str, dict[str, Decimal]]:
        scope = self._scope(account, include_children)
        names = sorted(scope) if account is None else [account_name(account)]
        result = {name: {} for name in names}
        if currency is not None:
            currency = parse_currency(currency)
        for transaction in self.list_transactions(end=as_of, status=status):
            for posting in transaction.postings:
                if posting.account not in scope or (currency and posting.currency != currency):
                    continue
                name = posting.account
                while name:
                    if name in result:
                        _accumulate(result[name], posting.currency, posting.amount)
                    if not include_children:
                        break
                    name = name.rpartition(":")[0]
        return result

    def balance(self, account: str, **options) -> dict[str, Decimal]:
        name = account_name(account)
        return self.balances(name, **options)[name]

    def register(
        self, account: str, *, start=None, end=None, include_children=True,
        status=None, currency=None, include_voided=False,
    ) -> list[RegisterEntry]:
        """Net each transaction per currency, including earlier activity in the running total."""
        start, end = _date_range(start, end)
        scope = self._scope(account, include_children)
        if currency is not None:
            currency = parse_currency(currency)
        running = {}
        entries = []
        for transaction in self.list_transactions(end=end, status=status, include_voided=include_voided):
            changes = {}
            for posting in transaction.postings:
                if posting.account in scope and (currency is None or posting.currency == currency):
                    _accumulate(changes, posting.currency, posting.amount)
            for code, amount in changes.items():
                _accumulate(running, code, amount)
                if transaction.date >= start:
                    entries.append(RegisterEntry(transaction, code, amount, running[code]))
        return entries
