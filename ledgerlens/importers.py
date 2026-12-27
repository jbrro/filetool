"""CSV transaction importing with validation, rules, and deduplication."""

import csv
import hashlib
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from .dates import parse_date
from .models import Posting, Transaction, account_name
from .money import format_amount, parse_amount, parse_currency
from .rules import apply_rule


@dataclass(frozen=True)
class ImportErrorRow:
    row: int
    error: str

    def to_dict(self):
        return {"row": self.row, "error": self.error}


@dataclass(frozen=True)
class ImportResult:
    imported: int
    skipped: int
    errors: tuple[ImportErrorRow, ...]
    transactions: tuple[Transaction, ...]
    dry_run: bool = False

    def to_dict(self):
        return {
            "imported": self.imported,
            "skipped": self.skipped,
            "errors": [item.to_dict() for item in self.errors],
            "transactions": [item.to_dict() for item in self.transactions],
            "dry_run": self.dry_run,
        }


def _column(headers, spec, *, required=True):
    if spec is None:
        if required:
            raise ValueError("column mapping is required")
        return None
    text = str(spec).strip()
    try:
        index = int(text)
    except ValueError:
        folded = {header.strip().casefold(): index for index, header in enumerate(headers)}
        if text.casefold() not in folded:
            if required:
                raise ValueError(f"column not found: {spec}")
            return None
        return folded[text.casefold()]
    if index < 0 or index >= len(headers):
        raise ValueError(f"column index out of range: {spec}")
    return index


def _parse_row_date(value, formats):
    value = value.strip()
    for pattern in formats:
        try:
            return datetime.strptime(value, pattern).date()
        except ValueError:
            continue
    try:
        return parse_date(value)
    except ValueError as error:
        raise ValueError(f"invalid date: {value}") from error


def transaction_hash(day, amount, payee, memo):
    raw = "\x1f".join((day.isoformat(), format_amount(amount), payee.strip(), memo.strip()))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _known_hashes(ledger, target_account):
    known = set(ledger.import_hashes)
    for transaction in ledger.list_transactions(include_voided=True):
        for posting in transaction.postings:
            if posting.account == target_account:
                known.add(transaction_hash(transaction.date, posting.amount,
                                           transaction.payee, transaction.memo))
                break
    return known


def _known_signatures(ledger, target_account):
    return {
        (entry.transaction.date, format_amount(entry.amount), entry.transaction.payee,
         entry.transaction.memo, entry.currency)
        for entry in ledger.register(target_account, include_voided=True) if entry.amount
    }


def import_csv(
    ledger, path: str | Path, *, target_account, default_category_account,
    date_col="date", amount_col="amount", payee_col="payee", memo_col="memo",
    currency_col=None,
    date_formats=("%Y-%m-%d",), invert=False, currency="USD", tags=(),
    dry_run=False, all_or_nothing=False, delimiter=",",
):
    target_account = account_name(target_account)
    default_category_account = account_name(default_category_account)
    currency = parse_currency(currency)
    formats = tuple(
        part.strip() for value in date_formats for part in str(value).split(",") if part.strip()
    ) or ("%Y-%m-%d",)
    if target_account not in ledger._accounts:
        raise ValueError(f"unknown account: {target_account}")
    if default_category_account not in ledger._accounts:
        raise ValueError(f"unknown account: {default_category_account}")
    if not isinstance(tags, (list, tuple)):
        raise ValueError("import tags must be a list")

    rows = []
    with Path(path).open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, delimiter=delimiter)
        try:
            headers = next(reader)
        except StopIteration:
            return ImportResult(0, 0, (), (), dry_run)
        for row_number, values in enumerate(reader, start=2):
            rows.append((row_number, values))

    indexes = {
        "date": _column(headers, date_col),
        "amount": _column(headers, amount_col),
        "payee": _column(headers, payee_col, required=False),
        "memo": _column(headers, memo_col, required=False),
        "currency": _column(headers, currency_col, required=currency_col is not None),
    }
    has_currency_column = indexes["currency"] is not None
    known = (_known_signatures(ledger, target_account) if has_currency_column
             else _known_hashes(ledger, target_account))
    staged = []
    errors = []
    skipped = 0
    for row_number, values in rows:
        try:
            def value_for(name, default=""):
                index = indexes[name]
                return default if index is None or index >= len(values) else values[index].strip()

            day = _parse_row_date(value_for("date"), formats)
            amount = parse_amount(value_for("amount"))
            if invert:
                amount = amount.copy_negate()
            payee = value_for("payee")
            memo = value_for("memo")
            row_currency = parse_currency(value_for("currency")) if has_currency_column else currency
            row_hash = transaction_hash(day, amount, payee, memo)
            signature = (day, format_amount(amount), payee, memo, row_currency) if has_currency_column else row_hash
            if signature in known:
                skipped += 1
                continue
            category, rule_tags = apply_rule(ledger.rules, payee, default_category_account, tags)
            postings = (Posting(target_account, amount, row_currency),
                        Posting(category, amount.copy_negate(), row_currency))
            transaction = Transaction(
                day, postings, payee=payee, memo=memo,
                tags=tuple(dict.fromkeys((*tags, *rule_tags))),
            )
            transaction.validate_accounts(ledger._accounts)
            staged.append((transaction, row_hash))
            known.add(signature)
        except (IndexError, TypeError, ValueError) as error:
            errors.append(ImportErrorRow(row_number, str(error)))

    if not (all_or_nothing and errors) and not dry_run:
        for transaction, row_hash in staged:
            ledger.add_transaction(transaction)
            ledger.import_hashes.add(row_hash)
    return ImportResult(len(staged), skipped, tuple(errors),
                        tuple(transaction for transaction, _ in staged), dry_run)
