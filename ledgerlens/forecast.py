"""Short-horizon asset balance projections."""

from collections import defaultdict
from datetime import date
from decimal import Decimal

from .dates import parse_date
from .money import add_amounts, format_amount, parse_currency
from .reports import _month_end, _month_shift, _month_start


def _account_changes(ledger, start, end):
    changes = defaultdict(lambda: defaultdict(Decimal))
    for transaction in ledger.list_transactions(start=start, end=end):
        postings = [
            posting for posting in transaction.postings
            if ledger._accounts[posting.account].type == "asset"
        ]
        if len(postings) > 1 and not any(
            ledger._accounts[posting.account].type != "asset" for posting in transaction.postings
        ):
            continue
        for posting in postings:
            changes[(posting.account, posting.currency)][posting.currency] = add_amounts(
                changes[(posting.account, posting.currency)].get(posting.currency, Decimal(0)),
                posting.amount,
            )
    return {key: values[currency] for key, values in changes.items() for currency in values}


def _trailing_average(ledger, as_of, trailing_months):
    month = f"{as_of.year:04d}-{as_of.month:02d}"
    totals = defaultdict(Decimal)
    for offset in range(trailing_months, 0, -1):
        name = _month_shift(month, -offset)
        for key, amount in _account_changes(ledger, _month_start(name), _month_end(name)).items():
            totals[key] = add_amounts(totals[key], amount)
    divisor = Decimal(trailing_months)
    return {key: value / divisor for key, value in totals.items()}


def _recurring_changes(ledger, start, end):
    changes = defaultdict(Decimal)
    for item in ledger.recurring:
        for occurrence in item.dates_until(end):
            if occurrence < start:
                continue
            if occurrence > end:
                break
            source = ledger._accounts[item.source]
            destination = ledger._accounts[item.destination]
            if source.type == "asset":
                changes[(item.source, item.currency)] = add_amounts(
                    changes[(item.source, item.currency)], item.amount.copy_negate(),
                )
            if destination.type == "asset":
                changes[(item.destination, item.currency)] = add_amounts(
                    changes[(item.destination, item.currency)], item.amount,
                )
    return changes


def forecast(ledger, months, as_of=None, trailing_months=3, currency=None):
    if type(months) is not int or not 1 <= months <= 12:
        raise ValueError("months must be an integer from 1 to 12")
    if type(trailing_months) is not int or not 1 <= trailing_months <= 60:
        raise ValueError("trailing months must be a positive integer no greater than 60")
    if as_of is None:
        as_of = max((item.date for item in ledger.list_transactions()), default=date.today())
    else:
        as_of = parse_date(as_of)
    if currency is not None:
        currency = parse_currency(currency)

    balances = ledger.balances(as_of=as_of, include_children=False, currency=currency)
    states = {}
    for account in ledger.list_accounts(include_closed=True, account_type="asset"):
        for code, amount in balances.get(account.name, {}).items():
            states[(account.name, code)] = amount
    for item in ledger.recurring:
        for account in (item.source, item.destination):
            if ledger._accounts[account].type == "asset" and (currency is None or item.currency == currency):
                states.setdefault((account, item.currency), Decimal(0))
    averages = _trailing_average(ledger, as_of, trailing_months)
    for key in states:
        averages.setdefault(key, Decimal(0))
    month = f"{as_of.year:04d}-{as_of.month:02d}"
    rows = []
    warnings = []
    for offset in range(1, months + 1):
        month_name = _month_shift(month, offset)
        recurring = _recurring_changes(ledger, _month_start(month_name), _month_end(month_name))
        for key in sorted(states):
            starting = states[key]
            average = averages.get(key, Decimal(0))
            recurring_net = recurring.get(key, Decimal(0))
            projected = add_amounts(starting, add_amounts(average, recurring_net))
            negative = projected < 0
            row = {
                "month": month_name,
                "account": key[0],
                "currency": key[1],
                "starting_balance": starting,
                "average_monthly_net": average,
                "recurring_net": recurring_net,
                "projected_balance": projected,
                "negative": negative,
            }
            rows.append(row)
            if negative:
                warnings.append(
                    f"{month_name} {key[0]} projected negative: {format_amount(projected)} {key[1]}"
                )
            states[key] = projected
    return {
        "as_of": as_of,
        "months": months,
        "trailing_months": trailing_months,
        "rows": rows,
        "warnings": warnings,
    }


def to_dict(data):
    result = {key: value for key, value in data.items() if key not in {"rows"}}
    result["as_of"] = data["as_of"].isoformat()
    result["rows"] = [
        {**row, **{key: format_amount(row[key]) for key in
                   ("starting_balance", "average_monthly_net", "recurring_net", "projected_balance")}}
        for row in data["rows"]
    ]
    return result
