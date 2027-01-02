"""Human-readable PriceLedger reports."""

from .models import exact, money, quantity, rounded, unit_money


def _table(header, rows):
    if not rows:
        print("No matching records.")
        return
    lines = [header, *[[str(value) for value in row] for row in rows]]
    widths = [max(map(len, column)) for column in zip(*lines)]
    for line in lines:
        print("  ".join(cell.ljust(width) for cell, width in zip(line, widths)).rstrip())


def _percent(value):
    if value is None:
        return "-"
    amount = rounded(abs(value) * 100)
    sign = "+" if value > 0 else "-" if value < 0 else ""
    return f"{sign}{amount // 100}.{amount % 100:02d}%"


def _target(row, price):
    target = money(row["target_cents"])
    if row["target_met"] is None:
        return target
    if row["target_met"]:
        return f"{target} met"
    return f"above {target} before rounding" if unit_money(price) == target else f"above {target}"


def _count(number, noun):
    return f"{number} {noun}{'' if number == 1 else 's'}"


def _wanted(item):
    if item["unit"] == "packs":
        return _count(int(quantity(item["quantity"])), "pack")
    return f"{item['quantity']} {item['unit']}"


def _pack(row):
    prefix = f"{row['pack']} x " if row["pack"] != 1 else ""
    return f"{prefix}{row['quantity']} {row['unit']}"


def _name(row):
    return row["name"] + (" (archived)" if row["archived"] else "")


def _products(products):
    _table(["PRODUCT", "PER", "OBS", "USUAL", "LOW", "STORE", "LOW DATE", "LAST", "TARGET"], [
        [_name(row), row["basis"], row["observations"], unit_money(row["usual_cents"]),
         unit_money(row["lowest_cents"]), row["lowest_store"] or "-", row["lowest_date"] or "-",
         unit_money(row["last_cents"]), _target(row, row["last_cents"])] for row in products
    ])


def _show(result):
    product = result["product"]
    _products([product])
    print(f"Brand: {product['brand'] or '-'}  Category: {product['category'] or '-'}  Notes: {product['notes'] or '-'}")
    if not result["history"]:
        print("No price history.")
        return
    trend = result["trend"]
    print(f"90-day median: {unit_money(trend['recent_cents'])} vs prior {unit_money(trend['earlier_cents'])} "
          f"({_percent(trend['change_percent'])})")
    _table(["STORE", "OBS", "USUAL", "LOW", "LAST", "LAST DATE"], [
        [row["store"], row["observations"], unit_money(row["usual_cents"]), unit_money(row["lowest_cents"]),
         unit_money(row["last_cents"]), row["last_date"]] for row in result["stores"]
    ])
    print("History (newest first):")
    _table(["DATE", "STORE", "PACK", "PAID", "PER " + product["basis"], "PROMO", "NOTE"], [
        [row["date"], row["store"], _pack(row), money(row["price_cents"]), unit_money(row["unit_cents"]),
         "yes" if row["promo"] else "-", " ".join(row["note"].split()) or "-"] for row in result["history"]
    ])


def _check(result):
    store = f" at {result['store']}" if result["store"] else ""
    print(f"{_name(result)}{store}: {money(result['price_cents'])} for {_pack(result)} = "
          f"{unit_money(result['unit_cents'])}/{result['basis']} ({result['verdict']})")
    if result["observations"]:
        print(f"Usual: {unit_money(result['usual_cents'])} ({_percent(result['vs_usual_percent'])})  "
              f"Low: {unit_money(result['lowest_cents'])} ({_percent(result['vs_lowest_percent'])}) "
              f"at {result['best_store']} on {result['lowest_date']}")
    print(f"Target: {_target(result, result['unit_cents'])}")


def _estimate(result):
    items = result["items"]
    _table(["PRODUCT", "WANT", "BASE QTY", "BEST", "USUAL", "BEST STORE"], [
        [_name(row), _wanted(row),
         f"{exact(row['base_quantity'])} {row['base_unit']}" if row["base_quantity"] else "-",
         money(row["best_cents"]), money(row["usual_cents"]), row["best_store"] or "no history"] for row in items
    ])
    print(f"Known items: {len(items) - len(result['missing'])}/{len(items)}  "
          f"Best: {money(result['best_cents'])}  Usual: {money(result['usual_cents'])}")
    if result["stores"]:
        _table(["STORE", "COVERED", "SUBTOTAL", "MISSING"], [
            [row["store"], f"{row['covered']}/{len(items)}", money(row["total_cents"]),
             ", ".join(row["missing"]) or "-"]
            for row in result["stores"]
        ])


def _stats(result):
    totals = [_count(result[key], key[:-1]) for key in ("products", "observations", "stores")]
    print(f"As of {result['as_of']}: " + ", ".join(totals))
    print(f"Spent: {money(result['spent_cents'])}  Estimated savings: {money(result['savings_cents'])}")
    _table(["CATEGORY", "PRODUCTS", "OBS", "SPENT"], [
        [row["category"] or "(none)", row["products"], row["observations"], money(row["spent_cents"])]
        for row in result["categories"]
    ])
    for key in ("rises", "falls"):
        movements = [f"{row['name']} {_percent(row['change_percent'])}" for row in result[key]]
        print(f"90-day {key}: " + (", ".join(movements) or "-"))
    print(f"Stale ({_count(result['stale_days'], 'day')}): " + (", ".join(result["stale"]) or "-"))


def display(command, result):
    if command in ("list", "search"):
        _products(result["products"])
        if command == "search":
            for product in result["products"]:
                print(f"{product['name']}: {product['brand'] or '-'} / {product['category'] or '-'} / "
                      f"{product['notes'] or '-'}")
                for row in product["matching_observations"]:
                    print(f"  {row['date']}  {row['store']}  {row['note'] or '-'}")
    elif command == "show":
        _show(result)
    elif command == "check":
        _check(result)
    elif command == "stores":
        _table(["STORE", "PRODUCTS", "OBS", "CHEAPEST"], [
            [row["store"], row["products"], row["observations"], row["cheapest"]] for row in result["stores"]
        ])
    elif command == "deals":
        _table(["PRODUCT", "DATE", "STORE", "PAID/ASK", "UNIT PRICE", "REASON"], [
            [_name(row), row["date"] or "checked", row["store"] or "-", money(row["price_cents"]),
             f"{unit_money(row['unit_cents'])}/{row['basis']}",
             ", ".join(label for label, key in (("target", "target_met"), ("near low", "near_low")) if row[key])]
            for row in result["deals"]
        ])
    elif command == "estimate":
        _estimate(result)
    elif command == "stats":
        _stats(result)
    elif command == "log":
        row = result["observation"]
        print(f"logged {result['name']} at {row['store']}: {money(row['price_cents'])} for {_pack(row)} = "
              f"{unit_money(row['unit_cents'])}/{result['basis']}")
        for warning in result["warnings"]:
            print(f"WARNING: {warning}")
    elif "product" in result:
        print(f"{result['action']} product {result['product']['id']}: {result['product']['name']}")
    elif "item" in result:
        print(f"{result['action']} {result['name']}: {_wanted(result['item'])}")
    else:
        action, count = next(iter(result.items()))
        noun = "item" if command == "clear" else "product"
        print(f"{action} {_count(count, noun)}")
