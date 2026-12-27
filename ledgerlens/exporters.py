"""Portable CSV and full-fidelity JSON exports."""

import csv
import json
from pathlib import Path

from .models import account_name
from .money import format_amount, parse_currency
from .storage import atomic_writer, ledger_dict


def _prepare_path(path, force):
    path = Path(path)
    if path.exists() and not force:
        raise FileExistsError(f"export already exists: {path}; use --force to replace it")
    return path


def export_json(ledger, path, force=False):
    path = _prepare_path(path, force)
    data = ledger_dict(ledger)
    with atomic_writer(path, replace=force) as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")
    return {
        "path": str(path),
        "format": "json",
        "accounts": len(data["accounts"]),
        "transactions": len(data["transactions"]),
    }


def _default_account(ledger):
    accounts = ledger.list_accounts(include_closed=True, account_type="asset")
    if accounts:
        return accounts[0].name
    accounts = ledger.list_accounts(include_closed=True)
    return accounts[0].name if accounts else None


def export_csv(ledger, path, account=None, currency=None, force=False):
    account = _default_account(ledger) if account is None else account_name(account)
    if account is not None and account not in ledger._accounts:
        raise ValueError(f"unknown account: {account}")
    if currency is not None:
        currency = parse_currency(currency)
    path = _prepare_path(path, force)
    entries = ledger.register(account, currency=currency) if account is not None else []
    rows = 0
    with atomic_writer(path, replace=force) as stream:
        writer = csv.writer(stream)
        writer.writerow(("date", "amount", "payee", "memo", "currency"))
        for entry in entries:
            if entry.amount:
                transaction = entry.transaction
                writer.writerow((transaction.date.isoformat(), format_amount(entry.amount),
                                 transaction.payee, transaction.memo, entry.currency))
                rows += 1
    return {
        "path": str(path),
        "format": "csv",
        "account": account,
        "currency": currency,
        "rows": rows,
    }
