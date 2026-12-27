"""Command-line interface for local double-entry bookkeeping."""

import argparse
import json
import sys
from datetime import date
from pathlib import Path

from .dates import parse_date
from .budgets import parse_month, report_dicts, set_budget
from .importers import import_csv
from .ledger import Ledger
from .models import ACCOUNT_TYPES, STATUSES, Posting, Transaction
from .money import format_amount, parse_amount, parse_currency
from .forecast import forecast, to_dict as forecast_dict
from .exporters import export_csv, export_json
from .recurring import SCHEDULES, add_recurring, generate, remove_recurring, upcoming
from .reports import (
    balance_sheet,
    cashflow,
    income_statement,
    report_dict,
    spending,
    tags_totals,
    top_payees,
)
from .reconcile import clear_transaction, reconcile, to_dict as reconcile_dict
from .sample import create_sample
from .rules import add_rule, remove_rule
from .storage import SCHEMA_VERSION, load_ledger, save_ledger


def _options(parser, *, root=False):
    parser.add_argument(
        "--db", type=Path, default=Path("ledgerlens.json") if root else argparse.SUPPRESS,
        help="ledger file (default: ledgerlens.json)",
    )
    parser.add_argument(
        "--json", action="store_true", default=False if root else argparse.SUPPRESS,
        help="emit JSON instead of text",
    )
    return parser


def build_parser():
    parser = _options(argparse.ArgumentParser(
        prog="ledgerlens", description="Local double-entry personal finance ledger.",
    ), root=True)
    commands = parser.add_subparsers(dest="command", required=True)
    _options(commands.add_parser("init", help="create an empty ledger"))

    account = _options(commands.add_parser("account", help="manage accounts"))
    actions = account.add_subparsers(dest="action", required=True)
    create = _options(actions.add_parser("add", help="open an account"))
    create.add_argument("name")
    create.add_argument("--type", required=True, choices=ACCOUNT_TYPES)
    accounts = _options(actions.add_parser("list", help="list open accounts"))
    accounts.add_argument("--type", choices=ACCOUNT_TYPES)
    accounts.add_argument("--all", action="store_true", help="include closed accounts")
    close = _options(actions.add_parser("close", help="block new postings to an account"))
    close.add_argument("name")

    add = _options(commands.add_parser("add", help="record a transfer or split transaction"))
    add.add_argument("--date", type=parse_date, default=date.today(), metavar="YYYY-MM-DD")
    add.add_argument("--payee", default="")
    add.add_argument("--memo", default="")
    add.add_argument("--tag", action="append", default=[], help="repeat for multiple tags")
    add.add_argument("--status", choices=STATUSES, default="cleared")
    add.add_argument("--currency", type=parse_currency, default="USD")
    add.add_argument("--from", dest="source", metavar="ACCOUNT")
    add.add_argument("--to", dest="destination", metavar="ACCOUNT")
    add.add_argument("--amount", type=parse_amount, help="positive transfer amount")
    add.add_argument(
        "--posting", action="append", nargs="+", metavar="FIELD",
        help="repeat ACCOUNT AMOUNT [CURRENCY] or ACCOUNT=AMOUNT[:CURRENCY] instead of a transfer",
    )

    listing = _options(commands.add_parser("list", help="list transactions in date order"))
    listing.add_argument("--account")
    listing.add_argument("--payee", help="case-insensitive substring")
    listing.add_argument("--tag")
    listing.add_argument("--all", "--include-voided", action="store_true", help="include voids")
    show = _options(commands.add_parser("show", help="show one transaction, including voids"))
    show.add_argument("id")
    void = _options(commands.add_parser("void", help="void a transaction without deleting it"))
    void.add_argument("id")
    clear = _options(commands.add_parser("clear", help="mark a pending transaction cleared"))
    clear.add_argument("id")
    reconciliation = _options(commands.add_parser("reconcile", help="reconcile an account to a statement"))
    reconciliation.add_argument("account")
    reconciliation.add_argument("--statement-balance", required=True, type=parse_amount)
    reconciliation.add_argument("--as-of", required=True, type=parse_date, metavar="YYYY-MM-DD")
    reconciliation.add_argument("--currency", type=parse_currency, default="USD")
    reconciliation.add_argument("--no-children", action="store_true")

    balance = _options(commands.add_parser("balance", help="show balances by account and currency"))
    balance.add_argument("account", nargs="?", help="default: all registered accounts")
    balance.add_argument("--as-of", type=parse_date, metavar="YYYY-MM-DD")
    register = _options(commands.add_parser("register", help="show activity and running balances"))
    register.add_argument("account")
    for report in (listing, register):
        report.add_argument("--start", "--from", type=parse_date, metavar="YYYY-MM-DD")
        report.add_argument("--end", "--to", type=parse_date, metavar="YYYY-MM-DD")
    for report in (listing, balance, register):
        report.add_argument("--status", choices=STATUSES)
        report.add_argument("--currency", type=parse_currency)
        report.add_argument("--no-children", action="store_true", help="match only the named account")

    importer = _options(commands.add_parser("import", help="import transactions from CSV"))
    importer.add_argument("csv_file", type=Path)
    importer.add_argument("target_account_pos", nargs="?")
    importer.add_argument("default_category_account_pos", nargs="?")
    importer.add_argument("--target-account", "--account", dest="target_account")
    importer.add_argument("--default-category-account", "--category-account", dest="default_category_account")
    importer.add_argument("--date-col", default="date")
    importer.add_argument("--amount-col", default="amount")
    importer.add_argument("--payee-col", default="payee")
    importer.add_argument("--memo-col", default="memo")
    importer.add_argument("--currency-col")
    importer.add_argument("--date-format", "--date-formats", dest="date_formats", action="append")
    importer.add_argument("--invert", action="store_true", help="invert imported amounts")
    importer.add_argument("--currency", type=parse_currency, default="USD")
    importer.add_argument("--tag", action="append", default=[])
    importer.add_argument("--dry-run", action="store_true")
    importer.add_argument("--all-or-nothing", action="store_true")
    importer.add_argument("--delimiter", default=",")

    rule = _options(commands.add_parser("rule", help="manage CSV import rules"))
    rule_actions = rule.add_subparsers(dest="action", required=True)
    rule_add = _options(rule_actions.add_parser("add", help="add a payee regex rule"))
    rule_add.add_argument("pattern_pos", nargs="?")
    rule_add.add_argument("category_account_pos", nargs="?")
    rule_add.add_argument("--pattern", "--regex", dest="pattern_opt")
    rule_add.add_argument("--category-account", "--account", dest="category_account_opt")
    rule_add.add_argument("--tag", action="append", default=[])
    _options(rule_actions.add_parser("list", help="list import rules"))
    rule_remove = _options(rule_actions.add_parser("remove", help="remove an import rule"))
    rule_remove.add_argument("id")

    budget = _options(commands.add_parser("budget", help="manage monthly budgets"))
    budget_actions = budget.add_subparsers(dest="action", required=True)
    budget_set = _options(budget_actions.add_parser("set", help="set a monthly budget"))
    budget_set.add_argument("account_pos", nargs="?")
    budget_set.add_argument("amount_pos", nargs="?")
    budget_set.add_argument("--account", dest="account_opt")
    budget_set.add_argument("--amount", dest="amount_opt")
    budget_set.add_argument("--month", required=True, type=parse_month)
    budget_set.add_argument("--currency", type=parse_currency, default="USD")
    budget_set.add_argument("--carryover", action="store_true")
    budget_list = _options(budget_actions.add_parser("list", help="list configured budgets"))
    budget_list.add_argument("--month", type=parse_month)
    budget_report = _options(budget_actions.add_parser("report", help="report a monthly budget"))
    budget_report.add_argument("--month", required=True, type=parse_month)

    recurring = _options(commands.add_parser("recurring", help="manage recurring transactions"))
    recurring_actions = recurring.add_subparsers(dest="action", required=True)
    recurring_add = _options(recurring_actions.add_parser("add", help="add a recurring transfer"))
    recurring_add.add_argument("--start", required=True, type=parse_date)
    recurring_add.add_argument("--schedule", "--frequency", choices=SCHEDULES, required=True)
    recurring_add.add_argument("--from", dest="source", required=True)
    recurring_add.add_argument("--to", dest="destination", required=True)
    recurring_add.add_argument("--amount", required=True, type=parse_amount)
    recurring_add.add_argument("--currency", type=parse_currency, default="USD")
    recurring_add.add_argument("--payee", default="")
    recurring_add.add_argument("--memo", default="")
    recurring_add.add_argument("--tag", action="append", default=[])
    recurring_add.add_argument("--status", choices=STATUSES, default="cleared")
    recurring_add.add_argument("--end", type=parse_date)
    recurring_add.add_argument("--count", type=int)
    _options(recurring_actions.add_parser("list", help="list recurring transfers"))
    recurring_remove = _options(recurring_actions.add_parser("remove", help="remove a recurring transfer"))
    recurring_remove.add_argument("id")
    recurring_upcoming = _options(recurring_actions.add_parser("upcoming", help="show upcoming occurrences"))
    recurring_upcoming.add_argument("--until", required=True, type=parse_date)
    recurring_generate = _options(recurring_actions.add_parser("generate", help="generate occurrences"))
    recurring_generate.add_argument("--until", required=True, type=parse_date)

    report = _options(commands.add_parser("report", help="run financial reports"))
    report_actions = report.add_subparsers(dest="report_name", required=True)
    income = _options(report_actions.add_parser(
        "income-statement", aliases=("income",), help="income and expense totals",
    ))
    income.set_defaults(report_name="income-statement")
    income.add_argument("--from", dest="start", type=parse_date, metavar="YYYY-MM-DD")
    income.add_argument("--to", dest="end", type=parse_date, metavar="YYYY-MM-DD")
    income.add_argument("--currency", type=parse_currency)
    sheet = _options(report_actions.add_parser("balance-sheet", help="net worth by account type"))
    sheet.add_argument("--as-of", type=parse_date, metavar="YYYY-MM-DD")
    sheet.add_argument("--currency", type=parse_currency)
    flow = _options(report_actions.add_parser(
        "cashflow", aliases=("cash-flow",), help="monthly cash flow",
    ))
    flow.set_defaults(report_name="cashflow")
    flow.add_argument("--months", type=int, required=True)
    flow.add_argument("--as-of", type=parse_date, metavar="YYYY-MM-DD")
    flow.add_argument("--currency", type=parse_currency)
    spend = _options(report_actions.add_parser("spending", help="spending by category"))
    spend.add_argument("--month", required=True, type=parse_month, metavar="YYYY-MM")
    spend.add_argument("--currency", type=parse_currency)
    payees = _options(report_actions.add_parser(
        "top-payees", aliases=("top_payees",), help="largest expense payees",
    ))
    payees.set_defaults(report_name="top-payees")
    payees.add_argument("--limit", type=int, default=10)
    payees.add_argument("--from", dest="start", type=parse_date, metavar="YYYY-MM-DD")
    payees.add_argument("--to", dest="end", type=parse_date, metavar="YYYY-MM-DD")
    payees.add_argument("--currency", type=parse_currency)
    tags = _options(report_actions.add_parser(
        "tags", aliases=("tag-totals", "tags-totals"), help="expense totals by tag",
    ))
    tags.set_defaults(report_name="tags")
    tags.add_argument("tags_action", nargs="?", choices=("totals",))
    tags.add_argument("--from", dest="start", type=parse_date, metavar="YYYY-MM-DD")
    tags.add_argument("--to", dest="end", type=parse_date, metavar="YYYY-MM-DD")
    tags.add_argument("--currency", type=parse_currency)
    forecast_command = _options(commands.add_parser("forecast", help="project future asset balances"))
    forecast_command.add_argument("--months", type=int, required=True)
    forecast_command.add_argument("--as-of", type=parse_date, metavar="YYYY-MM-DD")
    forecast_command.add_argument("--trailing-months", type=int, default=3)
    forecast_command.add_argument("--currency", type=parse_currency)

    exporter = _options(commands.add_parser("export", help="export ledger data"))
    export_actions = exporter.add_subparsers(dest="export_format", required=True)
    csv_export = _options(export_actions.add_parser("csv", help="export bank-shaped CSV"))
    csv_export.add_argument("path", type=Path)
    csv_export.add_argument("--account")
    csv_export.add_argument("--currency", type=parse_currency)
    csv_export.add_argument("--force", action="store_true")
    json_export = _options(export_actions.add_parser("json", help="export full-fidelity JSON"))
    json_export.add_argument("path", type=Path)
    json_export.add_argument("--force", action="store_true")
    sample = _options(commands.add_parser("sample", help="create a realistic demonstration ledger"))
    sample.add_argument("path", type=Path)
    sample.add_argument("--force", action="store_true")
    return parser


def _posting(parts, currency):
    if len(parts) == 1 and "=" in parts[0]:
        name, value = parts[0].rsplit("=", 1)
        amount, separator, code = value.partition(":")
        return Posting(name, amount, code if separator else currency)
    if len(parts) == 2:
        return Posting(*parts, currency)
    if len(parts) == 3:
        return Posting(*parts)
    raise ValueError("expected --posting ACCOUNT AMOUNT [CURRENCY]")


def _add(ledger, args):
    details = dict(payee=args.payee, memo=args.memo, tags=args.tag, status=args.status)
    if args.posting:
        postings = [_posting(parts, args.currency) for parts in args.posting]
        return ledger.add_transaction(Transaction(args.date, postings, **details))
    return ledger.transfer(
        args.date, args.source, args.destination, args.amount, args.currency, **details,
    )


def _account_text(account):
    state = "closed" if account.closed else "open"
    return f"{account.name}  {account.type}  {state}"


def _transaction_text(transaction):
    status = "VOID" if transaction.voided else transaction.status
    title = f"{transaction.date}  {transaction.id}  {status}  {transaction.payee}"
    if transaction.memo:
        title += f"  {transaction.memo}"
    for tag in transaction.tags:
        title += f"  #{tag}"
    lines = [title.rstrip()]
    for posting in transaction.postings:
        lines.append(f"  {posting.account}  {format_amount(posting.amount)} {posting.currency}")
    return "\n".join(lines)


def _output(args, data, text):
    print(json.dumps(data, ensure_ascii=False, indent=2) if args.json else text)


def _report(ledger, args):
    options = dict(account=args.account, include_children=not args.no_children,
                   status=args.status, currency=args.currency)
    if args.command == "balance":
        balances = ledger.balances(as_of=args.as_of, **options)
        formatted = {
            name: {code: format_amount(amount) for code, amount in sorted(totals.items())}
            for name, totals in balances.items()
        }
        lines = []
        for name, totals in formatted.items():
            amounts = ", ".join(f"{amount} {code}" for code, amount in totals.items())
            lines.append(f"{name}  {amounts or '0.00'}")
        _output(args, {"balances": formatted}, "\n".join(lines) or "No accounts.")
        return

    options.update(start=args.start, end=args.end)
    if args.command == "list":
        transactions = ledger.list_transactions(
            payee=args.payee, tag=args.tag, include_voided=args.all, **options,
        )
        _output(args, {"transactions": [item.to_dict() for item in transactions]},
                "\n".join(map(_transaction_text, transactions)) or "No transactions.")
        return

    entries = []
    lines = []
    for entry in ledger.register(**options):
        transaction = entry.transaction
        amount = format_amount(entry.amount)
        balance = format_amount(entry.balance)
        entries.append({
            "id": transaction.id, "date": transaction.date.isoformat(),
            "payee": transaction.payee, "memo": transaction.memo, "status": transaction.status,
            "currency": entry.currency, "amount": amount, "balance": balance,
        })
        lines.append(
            f"{transaction.date}  {transaction.id}  {transaction.status}  {transaction.payee}  "
            f"{amount} {entry.currency}  balance {balance} {entry.currency}"
        )
    _output(args, {"account": args.account, "entries": entries},
            "\n".join(lines) or "No activity.")


def _import_command(ledger, args):
    target_account = _resolved(args.target_account_pos, args.target_account, "target account")
    default_category_account = _resolved(
        args.default_category_account_pos, args.default_category_account, "default category account",
    )
    result = import_csv(
        ledger, args.csv_file, target_account=target_account,
        default_category_account=default_category_account, date_col=args.date_col,
        amount_col=args.amount_col, payee_col=args.payee_col, memo_col=args.memo_col,
        currency_col=args.currency_col,
        date_formats=args.date_formats or ("%Y-%m-%d",), invert=args.invert,
        currency=args.currency, tags=args.tag, dry_run=args.dry_run,
        all_or_nothing=args.all_or_nothing, delimiter=args.delimiter,
    )
    if not args.dry_run and not (args.all_or_nothing and result.errors):
        save_ledger(args.db, ledger)
    lines = [f"imported {result.imported}, skipped {result.skipped}"]
    if args.dry_run:
        lines[0] += " (dry run)"
    lines.extend(f"row {item.row}: {item.error}" for item in result.errors)
    _output(args, result.to_dict(), "\n".join(lines))
    return 1 if result.errors else 0


def _export_command(ledger, args):
    if args.path.exists() and args.path.samefile(args.db):
        raise ValueError("export destination must not be the source ledger")
    if args.export_format == "csv":
        data = export_csv(ledger, args.path, args.account, args.currency, args.force)
        _output(args, data, f"Exported {data['rows']} CSV row(s) to {args.path}")
    else:
        data = export_json(ledger, args.path, args.force)
        _output(args, data, f"Exported {data['transactions']} transaction(s) to {args.path}")
    return 0


def _resolved(value, option, label):
    result = option if option is not None else value
    if result is None:
        raise ValueError(f"{label} is required")
    return result


def _rules_command(ledger, args):
    if args.action == "list":
        data = {"rules": [item.to_dict() for item in ledger.rules]}
        text = "\n".join(f"{item.id}  {item.pattern}  {item.category_account}  "
                          f"{' '.join('#' + tag for tag in item.tags)}".rstrip()
                          for item in ledger.rules) or "No rules."
        _output(args, data, text)
        return 0
    if args.action == "remove":
        removed = remove_rule(ledger, args.id)
        save_ledger(args.db, ledger)
        _output(args, removed.to_dict(), f"Removed rule {removed.id}")
        return 0
    pattern = _resolved(args.pattern_pos, args.pattern_opt, "rule pattern")
    account = _resolved(args.category_account_pos, args.category_account_opt, "category account")
    item = add_rule(ledger, pattern, account, args.tag)
    save_ledger(args.db, ledger)
    _output(args, item.to_dict(), f"Added rule {item.id}")
    return 0


def _budget_text(row):
    state = " OVER-BUDGET" if row["over_budget"] else ""
    return (f"{row['account']}  budget {format_amount(row['budget'])} {row['currency']}  "
            f"actual {format_amount(row['actual'])}  remaining {format_amount(row['remaining'])}  "
            f"{format_amount(row['percent'])}%{state}")


def _budgets_command(ledger, args):
    if args.action == "set":
        account = _resolved(args.account_pos, args.account_opt, "budget account")
        amount = _resolved(args.amount_pos, args.amount_opt, "budget amount")
        item = set_budget(ledger, args.month, account, amount, args.currency, args.carryover)
        save_ledger(args.db, ledger)
        _output(args, item.to_dict(), f"Set {item.account} budget for {item.month}: {item.amount}")
        return 0
    if args.action == "list":
        items = [item for item in ledger.budgets if args.month is None or item.month == args.month]
        data = {"budgets": [item.to_dict() for item in sorted(items, key=lambda item: (item.month, item.account))]}
        text = "\n".join(f"{item.month}  {item.account}  {format_amount(item.amount)} {item.currency}"
                          f"{'  carryover' if item.carryover else ''}" for item in items) or "No budgets."
        _output(args, data, text)
        return 0
    rows = report_dicts(ledger, args.month)
    _output(args, {"month": args.month, "budgets": rows},
            "\n".join(_budget_text({**row, **{key: parse_amount(row[key]) for key in
                    ("budget", "actual", "remaining", "percent")}}) for row in rows) or "No budgets.")
    return 0


def _recurring_command(ledger, args):
    if args.action == "add":
        item = add_recurring(ledger, start_date=args.start, schedule=args.schedule,
                             source=args.source, destination=args.destination, amount=args.amount,
                             currency=args.currency, payee=args.payee, memo=args.memo,
                             tags=args.tag, status=args.status, end_date=args.end, count=args.count)
        save_ledger(args.db, ledger)
        _output(args, item.to_dict(), f"Added recurring entry {item.id}")
        return 0
    if args.action == "list":
        items = ledger.recurring
        _output(args, {"recurring": [item.to_dict() for item in items]},
                "\n".join(f"{item.id}  {item.schedule}  {item.start_date}  "
                          f"{item.source} -> {item.destination}  {format_amount(item.amount)} {item.currency}"
                          for item in items) or "No recurring entries.")
        return 0
    if args.action == "remove":
        item = remove_recurring(ledger, args.id)
        save_ledger(args.db, ledger)
        _output(args, item.to_dict(), f"Removed recurring entry {item.id}")
        return 0
    if args.action == "upcoming":
        rows = [{"date": day.isoformat(), "id": item.id, "payee": item.payee,
                 "source": item.source, "destination": item.destination,
                 "amount": format_amount(item.amount), "currency": item.currency}
                for day, item in upcoming(ledger, args.until)]
        _output(args, {"upcoming": rows}, "\n".join(
            f"{row['date']}  {row['id']}  {row['payee']}  {row['amount']} {row['currency']}"
            for row in rows) or "No upcoming entries.")
        return 0
    transactions = generate(ledger, args.until)
    save_ledger(args.db, ledger)
    _output(args, {"transactions": [item.to_dict() for item in transactions]},
            "\n".join(_transaction_text(item) for item in transactions) or "No transactions generated.")
    return 0


def _report3_text(name, data):
    if name == "income-statement":
        lines = [f"Income statement {data['from']} to {data['to']}"]
        for code, row in data["currencies"].items():
            lines.append(f"{code}  income {format_amount(row['income'])}  "
                         f"expenses {format_amount(row['expenses'])}  net {format_amount(row['net'])}")
        return "\n".join(lines)
    if name == "balance-sheet":
        lines = [f"Balance sheet as of {data['as_of'] or 'latest'}"]
        for code, row in data["currencies"].items():
            lines.append(f"{code}  " + "  ".join(
                f"{kind} {format_amount(row[kind])}"
                for kind in ("asset", "liability", "equity", "income", "expense")
            ) + f"  net worth {format_amount(row['net_worth'])}")
        return "\n".join(lines)
    if name == "cashflow":
        lines = [f"Cash flow {data['from']} to {data['to']}", "month       currency  in          out         net"]
        lines.extend(f"{row['month']}  {row['currency']:>8}  {format_amount(row['in']):>10}  "
                     f"{format_amount(row['out']):>10}  {format_amount(row['net']):>10}" for row in data["rows"])
        return "\n".join(lines)
    if name == "spending":
        lines = [f"Spending for {data['month']}"]
        for code, group in data["currencies"].items():
            lines.append(f"{code} total {format_amount(group['total'])}")
            lines.extend(f"  {row['category']}  {format_amount(row['amount']):>10}  {row['bar']}"
                         for row in group["categories"])
        return "\n".join(lines)
    if name == "top-payees":
        lines = [f"Top payees {data['from']} to {data['to']}"]
        for code, group in data["currencies"].items():
            lines.extend(f"{code}  {row['payee']}  {format_amount(row['amount'])}  ({row['count']})"
                         for row in group["payees"])
        return "\n".join(lines)
    lines = [f"Tags {data['from']} to {data['to']}"]
    for code, group in data["currencies"].items():
        lines.extend(f"{code}  #{row['tag']}  {format_amount(row['amount'])}  ({row['count']})"
                     for row in group["tags"])
    return "\n".join(lines)


def _financial_report_command(ledger, args):
    if args.report_name == "income-statement":
        data = income_statement(ledger, args.start, args.end, args.currency)
    elif args.report_name == "balance-sheet":
        data = balance_sheet(ledger, args.as_of, args.currency)
    elif args.report_name == "cashflow":
        data = cashflow(ledger, args.months, args.as_of, args.currency)
    elif args.report_name == "spending":
        data = spending(ledger, args.month, args.currency)
    elif args.report_name == "top-payees":
        data = top_payees(ledger, args.limit, args.start, args.end, args.currency)
    else:
        data = tags_totals(ledger, args.start, args.end, args.currency)
    _output(args, report_dict(data), _report3_text(args.report_name, data))
    return 0


def _reconcile_text(data):
    lines = [
        f"Reconciliation {data['account']} as of {data['as_of']} ({data['currency']})",
        f"statement {format_amount(data['statement_balance'])}  "
        f"cleared {format_amount(data['cleared_balance'])}  "
        f"difference {format_amount(data['difference'])}",
    ]
    lines.extend(
        f"{row['date']}  {row['id']}  {row['payee']}  {format_amount(row['amount'])} {row['currency']}"
        for row in data["uncleared_transactions"]
    )
    if not data["uncleared_transactions"]:
        lines.append("No uncleared transactions.")
    return "\n".join(lines)


def _forecast_text(data):
    lines = [f"Forecast as of {data['as_of']} for {data['months']} month(s)",
             "month       account                 currency  starting       average       recurring     projected"]
    lines.extend(
        f"{row['month']}  {row['account']:<23} {row['currency']:>8}  "
        f"{format_amount(row['starting_balance']):>12}  {format_amount(row['average_monthly_net']):>12}  "
        f"{format_amount(row['recurring_net']):>12}  {format_amount(row['projected_balance']):>12}"
        for row in data["rows"]
    )
    lines.extend(f"WARNING: {warning}" for warning in data["warnings"])
    if not data["rows"]:
        lines.append("No asset accounts.")
    return "\n".join(lines)


def run(args):
    if args.command == "sample":
        data = create_sample(args.path, args.force)
        _output(args, data, f"Created sample ledger at {args.path} ({data['transactions']} transactions)")
        return 0
    if args.command == "init":
        save_ledger(args.db, Ledger(), create_only=True)
        _output(args, {"path": str(args.db), "schema_version": SCHEMA_VERSION,
                       "current_schema_version": SCHEMA_VERSION},
                f"Initialized {args.db}")
        return

    try:
        ledger = load_ledger(args.db)
    except FileNotFoundError as error:
        raise ValueError(f"no ledger at {args.db}; run init first") from error

    if args.command == "import":
        return _import_command(ledger, args)
    if args.command == "rule":
        return _rules_command(ledger, args)
    if args.command == "budget":
        return _budgets_command(ledger, args)
    if args.command == "recurring":
        return _recurring_command(ledger, args)
    if args.command == "report":
        return _financial_report_command(ledger, args)
    if args.command == "clear":
        transaction = clear_transaction(ledger, args.id)
        save_ledger(args.db, ledger)
        _output(args, transaction.to_dict(), f"Cleared transaction {transaction.id}")
        return 0
    if args.command == "reconcile":
        data = reconcile(ledger, args.account, args.statement_balance, args.as_of, args.currency,
                         include_children=not args.no_children)
        _output(args, reconcile_dict(data), _reconcile_text(data))
        return 0
    if args.command == "forecast":
        data = forecast(ledger, args.months, args.as_of, args.trailing_months, args.currency)
        _output(args, forecast_dict(data), _forecast_text(data))
        return 0
    if args.command == "export":
        return _export_command(ledger, args)
    if args.command == "account":
        if args.action == "list":
            accounts = ledger.list_accounts(include_closed=args.all, account_type=args.type)
            _output(args, {"accounts": [item.to_dict() for item in accounts]},
                    "\n".join(map(_account_text, accounts)) or "No accounts.")
            return
        if args.action == "add":
            account = ledger.add_account(args.name, args.type)
        else:
            account = ledger.close_account(args.name)
        save_ledger(args.db, ledger)
        _output(args, account.to_dict(), _account_text(account))
    elif args.command in ("add", "show", "void"):
        if args.command == "add":
            transaction = _add(ledger, args)
        elif args.command == "void":
            transaction = ledger.void_transaction(args.id)
        else:
            transaction = ledger.get_transaction(args.id)
        if args.command != "show":
            save_ledger(args.db, ledger)
        _output(args, transaction.to_dict(), _transaction_text(transaction))
    else:
        _report(ledger, args)


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "add":
        transfer = (args.source, args.destination, args.amount)
        if args.posting and any(value is not None for value in transfer):
            parser.error("--posting cannot be combined with --from, --to or --amount")
        if not args.posting and None in transfer:
            parser.error("use --from, --to and --amount together or repeat --posting")
    try:
        return run(args) or 0
    except (OSError, ValueError) as error:
        print(f"ledgerlens: {error}", file=sys.stderr)
        return 1
    return 0
