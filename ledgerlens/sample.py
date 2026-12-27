"""Deterministic LedgerLens demonstration data."""

from datetime import date
from pathlib import Path

from .budgets import set_budget
from .exporters import export_json
from .ledger import Ledger
from .recurring import add_recurring, generate
from .rules import add_rule


def create_sample(path, force=False):
    path = Path(path)
    if path.exists() and not force:
        raise FileExistsError(f"sample destination already exists: {path}; use --force to replace it")

    ledger = Ledger()
    accounts = (
        ("Assets:Checking", "asset"),
        ("Assets:Savings", "asset"),
        ("Liabilities:Card", "liability"),
        ("Equity:Opening", "equity"),
        ("Income:Salary", "income"),
        ("Income:Freelance", "income"),
        ("Expenses:Housing", "expense"),
        ("Expenses:Food", "expense"),
        ("Expenses:Transport", "expense"),
        ("Expenses:Utilities", "expense"),
        ("Expenses:Entertainment", "expense"),
        ("Expenses:Shopping", "expense"),
    )
    for name, kind in accounts:
        ledger.add_account(name, kind)

    ledger.transfer("2024-01-01", "Equity:Opening", "Assets:Checking", 5000, memo="Opening balance")
    for month, salary in (("2024-01-02", 4200), ("2024-02-01", 4200), ("2024-03-01", 4300)):
        ledger.transfer(month, "Income:Salary", "Assets:Checking", salary, payee="Acme Payroll")
    ledger.transfer("2024-01-15", "Income:Freelance", "Assets:Checking", 650, payee="Studio Client")
    ledger.transfer("2024-02-15", "Income:Freelance", "Assets:Checking", 400, payee="Studio Client")
    ledger.transfer("2024-01-08", "Assets:Checking", "Assets:Savings", 500, memo="Emergency fund")
    ledger.transfer("2024-02-08", "Assets:Checking", "Assets:Savings", 500, memo="Emergency fund")
    ledger.transfer("2024-03-08", "Assets:Checking", "Assets:Savings", 500, memo="Emergency fund")
    ledger.transfer("2024-01-11", "Assets:Checking", "Expenses:Food", "84.25", payee="Café du Monde", tags=("food", "dining"))
    ledger.transfer("2024-02-12", "Assets:Checking", "Expenses:Food", "96.40", payee="Market Basket", tags=("food",))
    ledger.transfer("2024-03-13", "Assets:Checking", "Expenses:Food", "102.10", payee="Market Basket", tags=("food",))
    ledger.transfer("2024-01-20", "Liabilities:Card", "Expenses:Entertainment", 55, payee="Cinema", tags=("fun",))
    ledger.transfer("2024-02-20", "Liabilities:Card", "Expenses:Shopping", 125, payee="Bookshop", tags=("shopping",))
    ledger.transfer("2024-03-20", "Liabilities:Card", "Expenses:Transport", "48.50", payee="Transit Pass", tags=("transport",))
    ledger.transfer("2024-02-25", "Assets:Checking", "Liabilities:Card", 55, memo="Card payment")
    ledger.transfer("2024-03-25", "Assets:Checking", "Liabilities:Card", 125, memo="Card payment")

    add_recurring(ledger, start_date="2024-01-03", schedule="monthly",
                  source="Assets:Checking", destination="Expenses:Housing", amount=1450,
                  payee="Home Rent", tags=("housing",), count=12, id="rent-plan")
    add_recurring(ledger, start_date="2024-01-18", schedule="monthly",
                  source="Assets:Checking", destination="Expenses:Utilities", amount=145,
                  payee="City Utilities", tags=("utilities",), count=12, id="utilities-plan")
    generate(ledger, date(2024, 3, 31))

    for month in ("2024-01", "2024-02", "2024-03"):
        set_budget(ledger, month, "Expenses:Housing", 1500)
        set_budget(ledger, month, "Expenses:Food", 450, carryover=month != "2024-01")
        set_budget(ledger, month, "Expenses:Transport", 180)
        set_budget(ledger, month, "Expenses:Entertainment", 120)
    add_rule(ledger, r"Café|Market", "Expenses:Food", ("food",))
    add_rule(ledger, r"Transit", "Expenses:Transport", ("transport",))
    export_json(ledger, path, force=force)
    return {
        "path": str(path),
        "accounts": len(ledger.list_accounts(include_closed=True)),
        "transactions": len(ledger.list_transactions(include_voided=True)),
        "budgets": len(ledger.budgets),
        "recurring": len(ledger.recurring),
        "rules": len(ledger.rules),
    }
