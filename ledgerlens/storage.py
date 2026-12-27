"""Versioned JSON snapshots with same-directory atomic writes."""

import json
import os
import tempfile
from contextlib import contextmanager
from dataclasses import fields
from pathlib import Path

from .ledger import Ledger
from .models import Account, Posting, Transaction
from .budgets import Budget
from .recurring import Recurring
from .rules import Rule

SCHEMA_VERSION = 2


def _unique_keys(pairs):
    record = {}
    for key, value in pairs:
        if key in record:
            raise ValueError(f"duplicate JSON key: {key}")
        record[key] = value
    return record


def _records(rows, model):
    if not isinstance(rows, list):
        raise ValueError(f"expected a list of {model.__name__} records")
    keys = {field.name for field in fields(model)}
    for row in rows:
        if not isinstance(row, dict) or row.keys() != keys:
            raise ValueError(f"invalid {model.__name__} fields")
        yield row


def _transaction(record):
    postings = []
    for row in _records(record["postings"], Posting):
        if not isinstance(row["amount"], str):
            raise ValueError("posting amounts must be decimal strings")
        postings.append(Posting(**row))
    return Transaction(**{**record, "postings": postings})


def load_ledger(path: str | Path) -> Ledger:
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique_keys)
        if not isinstance(data, dict):
            raise ValueError("invalid ledger fields")
        try:
            version = data["schema_version"]
        except KeyError as error:
            raise ValueError("invalid ledger fields") from error
        if type(version) is float and version == 2.0:
            version = 2
        if type(version) is not int or version not in (1, SCHEMA_VERSION):
            raise ValueError(f"unsupported schema version: {version}")
        required = {"schema_version", "accounts", "transactions"}
        optional = set() if version == 1 else {
            "rules", "budgets", "recurring", "import_hashes",
        }
        if data.keys() != required | optional:
            raise ValueError("invalid ledger fields")
        accounts = (Account(**row) for row in _records(data["accounts"], Account))
        transactions = (_transaction(row) for row in _records(data["transactions"], Transaction))
        ledger = Ledger(accounts, transactions)
        if version == SCHEMA_VERSION:
            if not isinstance(data["rules"], list):
                raise ValueError("expected a list of rules")
            if not isinstance(data["budgets"], list):
                raise ValueError("expected a list of budgets")
            if not isinstance(data["recurring"], list):
                raise ValueError("expected a list of recurring entries")
            if not isinstance(data["import_hashes"], list) or any(
                not isinstance(value, str) for value in data["import_hashes"]
            ):
                raise ValueError("invalid import hashes")
            ledger.rules = [Rule.from_dict(row) for row in data["rules"]]
            ledger.budgets = [Budget.from_dict(row) for row in data["budgets"]]
            ledger.recurring = [Recurring.from_dict(row) for row in data["recurring"]]
            ledger.import_hashes = set(data["import_hashes"])
        return ledger
    except (ValueError, RecursionError) as error:
        raise ValueError(f"invalid ledger {path}: {error}") from error


def ledger_dict(ledger: Ledger) -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "accounts": [account.to_dict() for account in ledger.list_accounts(include_closed=True)],
        "transactions": [item.to_dict() for item in ledger.list_transactions(include_voided=True)],
        "rules": [item.to_dict() for item in ledger.rules],
        "budgets": [item.to_dict() for item in ledger.budgets],
        "recurring": [item.to_dict() for item in ledger.recurring],
        "import_hashes": sorted(ledger.import_hashes),
    }


@contextmanager
def atomic_writer(path: Path, *, replace=False):
    """Publish complete files only, without clobbering a concurrent create."""
    if path.is_symlink():
        raise ValueError(f"refusing to replace a symbolic link: {path}")
    if path.exists():
        if not replace:
            raise FileExistsError(f"file already exists: {path}")
        if not path.is_file():
            raise ValueError(f"destination is not a file: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", newline="", dir=path.parent, prefix=f".{path.name}.", delete=False,
    )
    try:
        with temporary:
            yield temporary
            temporary.flush()
            os.fsync(temporary.fileno())
        if replace:
            os.replace(temporary.name, path)
        else:
            os.link(temporary.name, path)
    finally:
        Path(temporary.name).unlink(missing_ok=True)


def save_ledger(path: str | Path, ledger: Ledger, *, create_only=False) -> None:
    path = Path(path)
    replace = not create_only and path.exists()
    with atomic_writer(path, replace=replace) as stream:
        if replace:
            load_ledger(path)
        json.dump(ledger_dict(ledger), stream, indent=2, ensure_ascii=False, allow_nan=False)
        stream.write("\n")
