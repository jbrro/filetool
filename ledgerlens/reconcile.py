"""Bank and card reconciliation helpers."""

from decimal import Decimal

from .dates import parse_date
from .money import add_amounts, format_amount, parse_amount, parse_currency
from .models import account_name


def clear_transaction(ledger, transaction_id):
    return ledger.clear_transaction(transaction_id)


def reconcile(ledger, account, statement_balance, as_of, currency="USD", include_children=True):
    account = account_name(account)
    as_of = parse_date(as_of)
    currency = parse_currency(currency)
    statement_balance = parse_amount(statement_balance)
    cleared_balance = ledger.balance(
        account, include_children=include_children, as_of=as_of, status="cleared", currency=currency,
    ).get(currency, Decimal(0))
    uncleared = []
    scope = ledger._scope(account, include_children)
    for transaction in ledger.list_transactions(end=as_of, status="pending"):
        amount = Decimal(0)
        for posting in transaction.postings:
            if posting.account in scope and posting.currency == currency:
                amount = add_amounts(amount, posting.amount)
        if amount:
            uncleared.append({
                "id": transaction.id,
                "date": transaction.date,
                "payee": transaction.payee,
                "memo": transaction.memo,
                "amount": amount,
                "currency": currency,
                "status": transaction.status,
            })
    return {
        "account": account,
        "as_of": as_of,
        "currency": currency,
        "statement_balance": statement_balance,
        "cleared_balance": cleared_balance,
        "difference": add_amounts(statement_balance, cleared_balance.copy_negate()),
        "uncleared_transactions": uncleared,
    }


def to_dict(data):
    return {
        **data,
        "as_of": data["as_of"].isoformat(),
        **{key: format_amount(data[key]) for key in
           ("statement_balance", "cleared_balance", "difference")},
        "uncleared_transactions": [
            {**row, "date": row["date"].isoformat(), "amount": format_amount(row["amount"])}
            for row in data["uncleared_transactions"]
        ],
    }
