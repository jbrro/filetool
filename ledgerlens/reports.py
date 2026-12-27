"""Currency-aware financial reports for LedgerLens."""

import calendar
from collections import defaultdict
from datetime import date
from decimal import Decimal

from .budgets import parse_month
from .dates import parse_date
from .money import add_amounts, format_amount, parse_currency


REPORT_ACCOUNT_TYPES = ("asset", "liability", "income", "expense", "equity")


def _date_text(value):
    return parse_date(value).isoformat() if value is not None else None


def _month_start(month):
    month = parse_month(month)
    year, number = (int(part) for part in month.split("-"))
    return date(year, number, 1)


def _month_end(month):
    start = _month_start(month)
    return date(start.year, start.month, calendar.monthrange(start.year, start.month)[1])


def _month_shift(month, offset):
    start = _month_start(month)
    index = start.year * 12 + start.month - 1 + offset
    year, number = divmod(index, 12)
    return f"{year:04d}-{number + 1:02d}"


def _default_end(ledger, end=None):
    if end is not None:
        return parse_date(end)
    transactions = ledger.list_transactions()
    return max((item.date for item in transactions), default=date.today())


def _default_start(ledger, start, end):
    if start is not None:
        return parse_date(start)
    transactions = ledger.list_transactions(end=end)
    return min((item.date for item in transactions), default=end)


def _account_type(ledger, account):
    return ledger._accounts[account].type


def _accumulate(groups, currency, amount):
    groups[currency] = add_amounts(groups.get(currency, Decimal(0)), amount)


def _currencies(ledger):
    result = set()
    for transaction in ledger.list_transactions(include_voided=True):
        result.update(posting.currency for posting in transaction.postings)
    result.update(item.currency for item in ledger.budgets)
    result.update(item.currency for item in ledger.recurring)
    return sorted(result) or ["USD"]


def _filter_currencies(currencies, currency):
    if currency is None:
        return currencies
    return [parse_currency(currency)]


def _json_value(value):
    if isinstance(value, Decimal):
        return format_amount(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    return value


def to_json(data):
    """Convert a report returned by this module into CLI JSON data."""
    return _json_value(data)


def income_statement(ledger, start=None, end=None, currency=None):
    end = _default_end(ledger, end)
    start = _default_start(ledger, start, end)
    if start > end:
        raise ValueError("from date must not be after to date")
    totals = defaultdict(lambda: {"income": Decimal(0), "expenses": Decimal(0)})
    for transaction in ledger.list_transactions(start=start, end=end):
        for posting in transaction.postings:
            kind = _account_type(ledger, posting.account)
            if kind == "income":
                _accumulate(totals[posting.currency], "income", posting.amount.copy_negate())
            elif kind == "expense":
                _accumulate(totals[posting.currency], "expenses", posting.amount)
    currencies = _filter_currencies(sorted(set(totals) or set(_currencies(ledger))), currency)
    grouped = {}
    for code in currencies:
        row = totals[code]
        row["net"] = add_amounts(row["income"], row["expenses"].copy_negate())
        grouped[code] = row
    return {"from": start, "to": end, "currencies": grouped}


def balance_sheet(ledger, as_of=None, currency=None):
    as_of = parse_date(as_of) if as_of is not None else None
    totals = defaultdict(lambda: {kind: Decimal(0) for kind in REPORT_ACCOUNT_TYPES})
    for transaction in ledger.list_transactions(end=as_of):
        for posting in transaction.postings:
            _accumulate(totals[posting.currency], _account_type(ledger, posting.account), posting.amount)
    currencies = _filter_currencies(sorted(set(totals) or set(_currencies(ledger))), currency)
    grouped = {}
    for code in currencies:
        row = dict(totals[code])
        row["net_worth"] = add_amounts(row["asset"], row["liability"])
        grouped[code] = row
    return {"as_of": as_of, "currencies": grouped}


def _cashflow_month(ledger, start, end):
    result = defaultdict(lambda: {"in": Decimal(0), "out": Decimal(0), "net": Decimal(0)})
    for transaction in ledger.list_transactions(start=start, end=end):
        asset_postings = [
            posting for posting in transaction.postings
            if _account_type(ledger, posting.account) == "asset"
        ]
        if not asset_postings:
            continue
        if len(asset_postings) > 1 and not any(
            _account_type(ledger, posting.account) != "asset" for posting in transaction.postings
        ):
            continue
        for posting in asset_postings:
            if posting.amount > 0:
                _accumulate(result[posting.currency], "in", posting.amount)
            else:
                _accumulate(result[posting.currency], "out", posting.amount.copy_negate())
    for row in result.values():
        row["net"] = add_amounts(row["in"], row["out"].copy_negate())
    return result


def cashflow(ledger, months, as_of=None, currency=None):
    if type(months) is not int or not 1 <= months <= 120:
        raise ValueError("months must be a positive integer no greater than 120")
    end = _default_end(ledger, as_of)
    first_month = f"{end.year:04d}-{end.month:02d}"
    month_names = [_month_shift(first_month, offset) for offset in range(-(months - 1), 1)]
    available = _filter_currencies(_currencies(ledger), currency)
    rows = []
    for month in month_names:
        monthly = _cashflow_month(ledger, _month_start(month), min(end, _month_end(month)))
        for code in available:
            row = dict(monthly[code])
            row.update(month=month, currency=code)
            rows.append(row)
    return {"months": months, "from": month_names[0], "to": month_names[-1], "rows": rows}


def spending(ledger, month, currency=None):
    month = parse_month(month)
    totals = defaultdict(Decimal)
    counts = defaultdict(int)
    start, end = _month_start(month), _month_end(month)
    for transaction in ledger.list_transactions(start=start, end=end):
        for posting in transaction.postings:
            if _account_type(ledger, posting.account) == "expense":
                key = (posting.currency, posting.account)
                _accumulate(totals, key, posting.amount)
                counts[key] += 1
    codes = _filter_currencies(sorted({code for code, _ in totals} or set(_currencies(ledger))), currency)
    grouped = {}
    for code in codes:
        values = [
            {"category": account, "amount": amount, "count": counts[(code, account)]}
            for (row_code, account), amount in totals.items() if row_code == code
        ]
        values.sort(key=lambda row: row["category"])
        values.sort(key=lambda row: row["amount"], reverse=True)
        maximum = max((row["amount"] for row in values), default=Decimal(0))
        for row in values:
            width = max(1, int(row["amount"] * 30 / maximum)) if row["amount"] > 0 else 0
            row["bar"] = "#" * width
        total = Decimal(0)
        for row in values:
            total = add_amounts(total, row["amount"])
        grouped[code] = {"total": total, "categories": values}
    return {"month": month, "currencies": grouped}


def top_payees(ledger, limit=10, start=None, end=None, currency=None):
    if type(limit) is not int or limit < 1:
        raise ValueError("limit must be a positive integer")
    end = _default_end(ledger, end)
    start = _default_start(ledger, start, end)
    if start > end:
        raise ValueError("from date must not be after to date")
    totals = defaultdict(Decimal)
    counts = defaultdict(int)
    for transaction in ledger.list_transactions(start=start, end=end):
        for posting in transaction.postings:
            if _account_type(ledger, posting.account) == "expense":
                key = (posting.currency, transaction.payee or "(no payee)")
                _accumulate(totals, key, posting.amount)
                counts[key] += 1
    codes = _filter_currencies(sorted({code for code, _ in totals} or set(_currencies(ledger))), currency)
    grouped = {}
    for code in codes:
        values = [
            {"payee": payee, "amount": amount, "count": counts[(code, payee)]}
            for (row_code, payee), amount in totals.items() if row_code == code
        ]
        values.sort(key=lambda row: row["payee"])
        values.sort(key=lambda row: row["amount"], reverse=True)
        grouped[code] = {"payees": values[:limit]}
    return {"from": start, "to": end, "limit": limit, "currencies": grouped}


def tags_totals(ledger, start=None, end=None, currency=None):
    end = _default_end(ledger, end)
    start = _default_start(ledger, start, end)
    if start > end:
        raise ValueError("from date must not be after to date")
    totals = defaultdict(Decimal)
    counts = defaultdict(int)
    for transaction in ledger.list_transactions(start=start, end=end):
        amount_by_currency = defaultdict(Decimal)
        for posting in transaction.postings:
            if _account_type(ledger, posting.account) == "expense":
                _accumulate(amount_by_currency, posting.currency, posting.amount)
        for code, amount in amount_by_currency.items():
            for tag in transaction.tags:
                _accumulate(totals, (code, tag), amount)
                counts[(code, tag)] += 1
    codes = _filter_currencies(sorted({code for code, _ in totals} or set(_currencies(ledger))), currency)
    grouped = {}
    for code in codes:
        values = [
            {"tag": tag, "amount": amount, "count": counts[(code, tag)]}
            for (row_code, tag), amount in totals.items() if row_code == code
        ]
        values.sort(key=lambda row: row["tag"])
        values.sort(key=lambda row: row["amount"], reverse=True)
        grouped[code] = {"tags": values}
    return {"from": start, "to": end, "currencies": grouped}


def report_dict(data):
    return to_json(data)
