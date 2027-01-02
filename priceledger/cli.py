"""Command-line interface for PriceLedger."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path

from . import reports
from .display import display
from .models import (BASE, BASIS, UNITS, Observation, Product, ShoppingItem, cents, exact, parse_date,
                     positive_int, record, warnings)
from .storage import Database, export_csv, import_csv, load_database, write_database


def _argument(parse):
    def checked(value):
        try:
            return parse(value)
        except ValueError as error:
            raise argparse.ArgumentTypeError(str(error)) from error
    return checked


def _label(value):
    if not value.strip() or not value.strip().isprintable():
        raise ValueError("expected a non-empty, single-line label")
    return value.strip()


def build_parser():
    common = argparse.ArgumentParser(add_help=False, argument_default=argparse.SUPPRESS)
    common.add_argument("--db", type=Path, metavar="PATH", help="JSON database (default: ./priceledger.json)")
    common.add_argument("--today", type=_argument(parse_date), metavar="YYYY-MM-DD", help="override the local date")
    common.add_argument("--json", action="store_true", help="print machine-readable JSON")
    parser = argparse.ArgumentParser(prog="priceledger", parents=[common], allow_abbrev=False,
                                     description="Compare grocery pack prices and estimate a shopping list offline.")
    commands = parser.add_subparsers(dest="command", required=True)

    def command(name, description, aliases=()):
        child = commands.add_parser(name, description=description, help=description, aliases=aliases,
                                    parents=[common], allow_abbrev=False)
        child.set_defaults(command=name)
        return child

    def named(name, description):
        child = command(name, description)
        child.add_argument("product", type=_argument(_label), metavar="NAME", help="product name (case-insensitive)")
        return child

    add = named("add", "add a product")
    add.add_argument("kind", choices=BASE)
    edit = named("edit", "change product fields; use '' to clear an optional field")
    edit.add_argument("--name", type=_argument(_label), default=argparse.SUPPRESS)
    edit.add_argument("--kind", choices=BASE, default=argparse.SUPPRESS)
    for child in (add, edit):
        child.add_argument("--brand", type=str.strip, default=argparse.SUPPRESS)
        child.add_argument("--category", type=str.strip, default=argparse.SUPPRESS)
        child.add_argument("--target", dest="target_cents", type=_argument(cents if child is add else _edit_target),
                           metavar="AMOUNT", default=argparse.SUPPRESS,
                           help="buy at or below this price per 100g/100ml/each")
        child.add_argument("--notes", default=argparse.SUPPRESS)
    named("archive", "hide a product from list, deals and estimates")
    named("unarchive", "return a product to active views")
    remove = named("remove", "permanently delete a product, all its observations and its shopping item")
    remove.add_argument("--yes", required=True, action="store_true", help="confirm deletion including history")

    log = named("log", "record the total price paid for a pack")
    log.add_argument("store", type=_argument(_label), metavar="STORE")
    log.add_argument("--date", type=_argument(parse_date), metavar="YYYY-MM-DD", help="default: today")
    log.add_argument("--promo", action="store_true", help="mark as a promotion")
    log.add_argument("--note", default="", help="e.g. clearance or loyalty coupon")
    check = named("check", "compare a shelf price with history without recording a purchase")
    for child in (log, check):
        child.add_argument("price", type=_argument(cents), metavar="PRICE", help="total pack price, e.g. 3.49")
        child.add_argument("quantity", metavar="QTY", help="quantity per container, e.g. 330")
        child.add_argument("unit", type=str.lower, choices=UNITS)
    deals = command("deals", "find latest prices at target or near the low, plus an optional shelf price")
    deals.add_argument("--check", nargs=4, metavar=("NAME", "PRICE", "QTY", "UNIT"), help="also evaluate this offer")
    for child in (check, deals):
        child.add_argument("--store", type=_argument(_label), help="store for the shelf price")
    for child in (log, check, deals):
        child.add_argument("--pack", type=_argument(positive_int), metavar="N",
                           help="number of containers (default: 1)")

    listing = command("list", "list products with usual, lowest and latest unit prices", ("products",))
    named("show", "show a product's full history, store comparisons and 90-day trend")
    command("stores", "summarize store coverage and cheapest products")
    search = command("search", "search product names, brands, categories, stores and notes")
    search.add_argument("query", type=_argument(_label))
    stats = command("stats", "summarize spend, savings, categories, changes and stale products")
    stats.add_argument("--stale-days", type=_argument(positive_int), default=90, metavar="N", help="default: 90")

    want = named("want", "add or replace a shopping list quantity")
    want.add_argument("quantity", metavar="QTY")
    want.add_argument("unit", type=str.lower, choices=(*UNITS, "packs"), nargs="?",
                      help="default: g, ml or each; packs uses the most recent pack size")
    estimate = command("estimate", "estimate the shopping list at best, usual and store prices")
    named("check-off", "remove one item from the shopping list")
    clear = command("clear", "empty the entire shopping list, including archived items")
    clear.add_argument("--yes", required=True, action="store_true", help="confirm clearing the list")
    for child in (listing, deals, estimate):
        child.add_argument("--all", action="store_true", help="include archived products")

    sample = command("sample", "create example products, prices and shopping items relative to today")
    sample.add_argument("path", type=Path, nargs="?", metavar="PATH", help="destination instead of --db")
    sample.add_argument("--force", action="store_true", help="replace a non-empty valid database")
    export = command("export", "export the entire book to CSV", ("export-csv",))
    export.add_argument("--force", action="store_true", help="replace an existing export")
    load = command("import", "append a self-contained CSV batch without renumbering", ("import-csv",))
    for child in (export, load):
        child.add_argument("path", type=Path, metavar="PATH")
    return parser


def _edit_target(value):
    return cents(value) if value else None


def sample_database(today: date) -> Database:
    def ago(days):
        try:
            return today - timedelta(days=days)
        except OverflowError as error:
            raise ValueError("sample dates exceed the supported calendar") from error

    products = [Product(1, "Oats", "weight", "Mill House", "Pantry", 42, "Rolled, not instant"),
                Product(2, "Milk", "volume", category="Dairy", target_cents=20),
                Product(3, "Eggs", "count", category="Dairy", target_cents=25),
                Product(4, "Seltzer", "volume", category="Drinks"),
                Product(5, "Apples", "weight", category="Produce")]
    rows = [Observation(1, 1, "Corner", ago(120), 250, "500", "g"),
            Observation(2, 1, "Market", ago(95), 200, "500", "g", promo=True, note="Loyalty coupon"),
            Observation(3, 1, "Market", ago(30), 240, "500", "g"),
            Observation(4, 1, "Corner", ago(5), 243, "450", "g", note="Smaller bag"),
            Observation(5, 2, "Corner", ago(100), 240, "1", "l"),
            Observation(6, 2, "Market", ago(3), 380, "2", "l"),
            Observation(7, 3, "Market", ago(28), 360, "12", "each"),
            Observation(8, 3, "Corner", ago(2), 288, "12", "each", promo=True),
            Observation(9, 4, "Warehouse", ago(7), 396, "330", "ml", pack=6)]
    items = [ShoppingItem(1, "1", "kg"), ShoppingItem(2, "2", "packs"),
             ShoppingItem(3, "12", "each"), ShoppingItem(5, "500", "g")]
    return Database({product.id: product for product in products}, {row.id: row for row in rows},
                    {item.product_id: item for item in items}, len(products) + 1, len(rows) + 1)


def _product_change(database, args):
    names = ("name", "kind", "brand", "category", "target_cents", "notes")
    changes = {name: getattr(args, name) for name in names if hasattr(args, name)}
    if args.command == "add":
        product = Product(database.next_product_id, args.product, **changes)
        database.next_product_id += 1
        action = "added"
    else:
        product = database.product(args.product)
        if args.command == "remove":
            database.remove(product.id)
            return {"action": "removed", "product": record(product)}
        if args.command == "edit":
            if not changes:
                raise ValueError("edit requires at least one change")
            product = replace(product, **changes)
            action = "edited"
        else:
            product = replace(product, archived=args.command == "archive")
            action = args.command + "d"
    database.products[product.id] = product
    return {"action": action, "product": record(product)}


def _log(database, args):
    product = database.product(args.product)
    product.require_unit(args.unit)
    row = Observation(database.next_observation_id, product.id, args.store, args.date or args.today, args.price,
                      args.quantity, args.unit, args.pack or 1, args.promo, args.note)
    alerts = warnings(row, database.history(product.id))
    database.observations[row.id] = row
    database.next_observation_id += 1
    return {"name": product.name, "basis": BASIS[product.kind], "observation": reports.observation(row),
            "warnings": alerts}


def _shopping_change(database, args):
    if args.command == "clear":
        count = len(database.shopping)
        database.shopping.clear()
        return {"cleared": count}
    product = database.product(args.product)
    if args.command == "want":
        item = ShoppingItem(product.id, args.quantity, args.unit or BASE[product.kind])
        database.shopping[product.id] = item
        return {"action": "listed", "name": product.name, "item": record(item)}
    if product.id not in database.shopping:
        raise ValueError(f"{product.name!r} is not on the shopping list")
    item = database.shopping.pop(product.id)
    return {"action": "checked off", "name": product.name, "item": record(item)}


def run(args) -> dict:
    command, today = args.command, args.today
    path = args.path if command == "sample" and args.path else args.db
    database = load_database(path, today)
    as_of = {"as_of": today.isoformat()}
    if command == "list":
        return {**as_of, "products": reports.listing(database, args.all)}
    if command == "show":
        return {**as_of, **reports.show(database, database.product(args.product), today)}
    if command == "search":
        return {**as_of, "products": reports.search(database, args.query)}
    if command == "stores":
        return {**as_of, "stores": reports.stores(database)}
    if command == "stats":
        return {**as_of, **reports.stats(database, today, args.stale_days)}
    if command == "check":
        return {**as_of, **reports.check(database, database.product(args.product), args.price, args.quantity,
                                         args.unit, args.pack or 1, args.store)}
    if command == "deals":
        checked = None
        if args.check:
            name, price, amount, unit = args.check
            checked = reports.check(database, database.product(_label(name)), cents(price), amount,
                                    unit.lower(), args.pack or 1, args.store)
        elif args.pack or args.store:
            raise ValueError("--pack and --store require --check on deals")
        return {**as_of, "deals": reports.deals(database, args.all, checked)}
    if command == "estimate":
        return {**as_of, **reports.estimate(database, args.all)}
    if command == "export":
        export_csv(args.path, database, path, args.force)
        return {"exported": len(database.products)}
    if command == "import":
        merged = import_csv(args.path, database, today)
        result = {"imported": len(merged.products) - len(database.products)}
        database = merged
    elif command == "sample":
        if database.products and not args.force:
            raise ValueError("refusing to replace a non-empty database; use --force")
        database = sample_database(today)
        result = {"sampled": len(database.products)}
    elif command == "log":
        result = _log(database, args)
    elif command in ("want", "check-off", "clear"):
        result = _shopping_change(database, args)
    else:
        result = _product_change(database, args)
    write_database(path, database, today)
    return result


def main(argv=None):
    defaults = argparse.Namespace(db=Path("priceledger.json"), today=date.today(), json=False)
    args = build_parser().parse_args(argv, namespace=defaults)
    try:
        result = run(args)
        if args.json:
            print(json.dumps(result, default=exact, ensure_ascii=False, indent=2, allow_nan=False))
        else:
            display(args.command, result)
        return 0
    except (OSError, ValueError, csv.Error, OverflowError) as error:
        print(f"priceledger: {error}", file=sys.stderr)
        return 1
