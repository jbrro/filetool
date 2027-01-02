import csv
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Inexact, localcontext
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

from priceledger import reports
from priceledger.cli import main, sample_database
from priceledger.models import (Observation, Product, ShoppingItem, cents, exact, money, pack_size,
                                parse_date, positive_int, quantity, rounded, unit_money, warnings)
from priceledger.storage import CSV_FIELDS, Database, load_database, write_database


TODAY = date(2027, 1, 2)


def ago(days):
    return TODAY - timedelta(days=days)


class ModelTests(unittest.TestCase):
    def test_strict_dates(self):
        self.assertEqual(parse_date("2024-02-29"), date(2024, 2, 29))
        for value in ("2025-02-29", "20270102", "2026-W01-1", "2026-4-01", "2026-04-31", "", None, 0):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "YYYY-MM-DD"):
                parse_date(value)

    def test_money_is_integer_cents_even_above_float_precision(self):
        self.assertEqual([cents(value) for value in ("0.01", "2", "3.5", "001.23")], [1, 200, 350, 123])
        self.assertEqual(money(cents("9007199254740993.01")), "$9007199254740993.01")
        self.assertEqual(money(0), "$0.00")
        self.assertEqual(money(None), "-")

    def test_invalid_money(self):
        for value in ("0", "0.00", "-1", "+2", "3.", ".50", "3.333", "1e3", "nan", "1,000", "$4", "４", "", 3.0):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "price"):
                cents(value)

    def test_positive_integer_arguments(self):
        self.assertEqual(positive_int("12"), 12)
        for value in ("0", "-1", "+1", "", " 4", "4.0", "1_0", "１", True):
            with self.subTest(value=value), self.assertRaises(ValueError):
                positive_int(value)

    def test_strict_positive_quantity(self):
        self.assertEqual(quantity("0001.250"), Fraction(5, 4))
        for value in ("", " ", "0", "0.00", "-1", "+2", "1.", "1/3", "NaN", "Infinity", "1e-4", "１", 1, True):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "quantity"):
                quantity(value)

    def test_weight_factors(self):
        self.assertEqual(pack_size("1", "oz"), Fraction("28.349523125"))
        self.assertEqual(pack_size("1", "lb"), Fraction("453.59237"))
        self.assertEqual(pack_size("16", "oz"), pack_size("1", "lb"))
        self.assertEqual(pack_size("0.75", "kg"), pack_size("750", "g"))

    def test_volume_factors(self):
        self.assertEqual(pack_size("1", "fl-oz"), Fraction("29.5735295625"))
        self.assertEqual(pack_size("128", "fl-oz"), Fraction("3785.411784"))
        self.assertEqual(pack_size("1.25", "l"), pack_size("1250", "ml"))

    def test_count_units_and_invalid_multipliers(self):
        self.assertEqual(pack_size("6", "count", 2), pack_size("12.0", "each"))
        for args in (("1.5", "each", 2), ("1", "oz", False), ("1", "g", 0), ("1", "l", 2.0),
                     ("1", "g", -2), ("1", "pint", 1), ("1", [], 1)):
            with self.subTest(args=args), self.assertRaises(ValueError):
                pack_size(*args)

    def test_multipack_price_is_for_the_whole_pack(self):
        row = Observation(1, 1, "Market", TODAY, 399, "330", "ml", 6)
        self.assertEqual(row.size, 1980)
        self.assertEqual(row.unit_cents, Fraction(665, 33))
        self.assertEqual(replace(row, quantity="2", unit="each").unit_cents, Fraction(399, 12))
        self.assertEqual(replace(row, quantity="0.25", unit="kg").unit_cents, Fraction(399, 15))

    def test_exact_quantities_do_not_depend_on_decimal_precision(self):
        with localcontext() as context:
            context.prec = 3
            context.traps[Inexact] = True
            size = pack_size("0.123456789123456789", "oz", 5)
            self.assertEqual(size, Fraction("0.123456789123456789") * Fraction("28.349523125") * 5)
            self.assertEqual(Fraction(exact(size)), size)
            self.assertEqual(exact(Fraction(10, 3)), "10/3")
            self.assertEqual(exact(Fraction(3, 8)), "0.375")

    def test_human_rounding_is_half_up_only_at_display(self):
        self.assertEqual(rounded(Fraction(5, 2)), 3)
        self.assertEqual(unit_money(Fraction(1, 3)), "$0.0033")
        self.assertEqual(unit_money(Fraction("99.995")), "$1.00")
        self.assertEqual(unit_money(Fraction("21.50")), "$0.215")
        self.assertEqual(unit_money(Fraction(1, 10000)), "<$0.0001")
        self.assertEqual(unit_money(None), "-")

    def test_product_types_and_labels(self):
        product = Product(1, "Tea", "weight", notes="one\r\ntwo\t☃")
        for changes in ({"id": True}, {"name": ""}, {"name": " Tea"}, {"brand": "one\ntwo"}, {"kind": []},
                        {"kind": "g"}, {"category": None}, {"target_cents": 0}, {"target_cents": 2.5},
                        {"notes": "\x00"}, {"archived": 1}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(product, **changes)

    def test_observation_fields(self):
        row = Observation(1, 1, "Shop", TODAY, 300, "12", "each")
        for changes in ({"id": 0}, {"product_id": False}, {"store": ""}, {"store": " Store "},
                        {"date": datetime(2027, 1, 2)}, {"price_cents": True}, {"price_cents": -2},
                        {"quantity": 1}, {"pack": 0}, {"promo": 1}, {"note": []}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(row, **changes)

    def test_shopping_items(self):
        for args in ((True, "2", "g"), (1, "0", "packs"), (1, "1.25", "packs"), (1, "2", "box"), (1, "-2", "ml")):
            with self.subTest(args=args), self.assertRaises(ValueError):
                ShoppingItem(*args)

    def test_verdict_band_endpoints_and_ties(self):
        cases = {79: "cheapest ever", 80: "below usual", 94: "below usual", 95: "about usual",
                 100: "about usual", 105: "about usual", 106: "above usual", 120: "above usual", 121: "most expensive"}
        for price, expected in cases.items():
            with self.subTest(price=price):
                self.assertEqual(reports.verdict(price, 100, 80, 120), expected)

    def test_record_verdict_precedes_band_without_rounding(self):
        epsilon = Fraction(1, 10**32)
        self.assertEqual(reports.verdict(100 - epsilon, 100, 100, 100), "cheapest ever")
        self.assertEqual(reports.verdict(100 + epsilon, 100, 100, 100), "most expensive")
        self.assertEqual(reports.verdict(100, 100, 100, 100), "about usual")
        self.assertEqual(reports.verdict(95 - epsilon, 100, 90, 110), "below usual")
        self.assertEqual(reports.verdict(105 + epsilon, 100, 90, 110), "above usual")


class ShrinkflationTests(unittest.TestCase):
    def setUp(self):
        self.old = Observation(1, 1, "Store", ago(1), 400, "500", "g")
        self.new = Observation(2, 1, "Other", TODAY, 390, "450", "g")

    def test_lower_or_unchanged_pack_price_but_higher_unit_cost(self):
        for price in (390, 400, 420):
            alerts = warnings(replace(self.new, price_cents=price), [self.old])
            self.assertEqual(len(alerts), 1)
            self.assertIn("shrinkflation", alerts[0])
            self.assertIn("450 g vs 500 g", alerts[0])

    def test_more_than_five_percent_pack_price_rise(self):
        self.assertEqual(warnings(replace(self.new, price_cents=421), [self.old]), [])

    def test_no_increase_in_unit_price(self):
        for price in (359, 360):
            self.assertEqual(warnings(replace(self.new, price_cents=price), [self.old]), [])

    def test_already_seen_equivalent_size_including_multipacks(self):
        prior = replace(self.old, id=3, date=ago(2), quantity="0.15", unit="kg", pack=3)
        self.assertEqual(warnings(self.new, [prior, self.old]), [])
        self.assertEqual(warnings(replace(self.new, quantity="0.50", unit="kg", price_cents=410), [self.old]), [])

    def test_previous_by_date_and_id_not_insertion_order(self):
        cheap = replace(self.old, date=TODAY)
        expensive = replace(self.old, date=ago(1), id=3, price_cents=900)
        self.assertTrue(warnings(self.new, [cheap, expensive]))
        self.assertEqual(warnings(self.new, [replace(expensive, date=TODAY)]), [])
        self.assertEqual(warnings(self.new, []), [])


class PriceLedgerCase(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.base = Path(sandbox.name)
        self.db = self.base / "prices.json"
        self.copy = self.base / "copy.json"
        self.csv = self.base / "prices.csv"

    def invoke(self, *arguments, status=0, db=None, today=TODAY):
        output, errors = io.StringIO(), io.StringIO()
        argv = ["--db", str(db or self.db), "--today", str(today), *map(str, arguments)]
        with redirect_stdout(output), redirect_stderr(errors):
            try:
                result = main(argv)
            except SystemExit as error:
                result = error.code
        self.assertEqual(result, status, output.getvalue() + errors.getvalue())
        if status:
            self.assertEqual(output.getvalue(), "")
            self.assertIn("priceledger", errors.getvalue())
            self.assertNotIn("Traceback", errors.getvalue())
            return errors.getvalue()
        self.assertEqual(errors.getvalue(), "")
        return output.getvalue()

    def report(self, *arguments, **options):
        return json.loads(self.invoke("--json", *arguments, **options))

    def data(self):
        return json.loads(self.db.read_text(encoding="utf-8"))

    def unchanged(self, *arguments, status=1, **options):
        before = self.db.read_bytes()
        error = self.invoke(*arguments, status=status, **options)
        self.assertEqual(self.db.read_bytes(), before)
        return error


class ProductTests(PriceLedgerCase):
    def test_empty_reports_do_not_create_a_database(self):
        for command, key in (("list", "products"), ("stores", "stores"), ("deals", "deals"), ("estimate", "items")):
            self.assertEqual(self.report(command)[key], [])
            self.assertIn("No matching records", self.invoke(command))
        self.assertEqual(self.report("search", "food")["products"], [])
        self.assertEqual(self.report("stats")["savings_cents"], 0)
        self.assertFalse(self.db.exists())

    def test_global_options_before_and_after_commands(self):
        self.assertEqual(self.report("add", "Flour", "weight", "--db", self.copy)["action"], "added")
        result = json.loads(self.invoke("products", "--today", ago(10), "--db", self.copy, "--json"))
        self.assertEqual(result["as_of"], str(ago(10)))
        self.assertEqual(result["products"][0]["name"], "Flour")
        self.assertFalse(self.db.exists())

    def test_help_and_default_path_and_clock(self):
        for command in ((), ("deals",), ("log",), ("want",)):
            self.assertIn("--today", self.invoke(*command, "--help"))
        original = Path.cwd()
        try:
            os.chdir(self.base)
            with redirect_stdout(io.StringIO()) as output:
                self.assertEqual(main(["add", "Cans", "count"]), 0)
                self.assertTrue(Path("priceledger.json").is_file())
            with redirect_stdout(io.StringIO()) as output:
                self.assertEqual(main(["list", "--json"]), 0)
            self.assertEqual(json.loads(output.getvalue())["as_of"], date.today().isoformat())
        finally:
            os.chdir(original)

    def test_bad_syntax_and_blank_labels(self):
        for args in ((), ("add", " ", "count"), ("add", "Tea", "oz"), ("show", "two\nlines"),
                     ("add", "Tea", "weight", "--target", "0"), ("list", "--today", "2026-02-29"),
                     ("stats", "--stale-days", "0"), ("search", ""), ("sample", "--for")):
            with self.subTest(args=args):
                self.invoke(*args, status=2)
        self.assertFalse(self.db.exists())

    def test_add_edit_rename_and_clear_metadata_preserves_links(self):
        self.invoke("add", "  Coffee  ", "weight", "--category", " Pantry ", "--brand", " Beans ",
                    "--target", "1.25", "--notes", "First\nSecond")
        self.invoke("log", "COFFEE", "Shop", "5", 500, "g")
        self.invoke("want", "coffee", 200)
        row = self.report("edit", " coffee ", "--name", "Dark Roast")["product"]
        self.assertEqual((row["category"], row["brand"], row["notes"], row["target_cents"]),
                         ("Pantry", "Beans", "First\nSecond", 125))
        self.assertEqual(self.report("estimate")["items"][0]["name"], "Dark Roast")
        self.invoke("edit", "Dark Roast", "--category", "", "--brand", "", "--notes", "", "--target", "")
        row = self.report("show", "dark roast")["product"]
        self.assertEqual((row["id"], row["observations"], row["category"], row["brand"], row["notes"], row["target_cents"]),
                         (1, 1, "", "", "", None))

    def test_duplicate_names_include_archive_and_casefold(self):
        self.invoke("add", "Straße", "volume")
        self.invoke("archive", "strasse")
        self.assertIn("duplicate product", self.unchanged("add", " STRASSE ", "weight"))
        self.invoke("add", "Milk", "volume")
        self.assertIn("duplicate product", self.unchanged("edit", "Milk", "--name", "straße"))

    def test_edit_kind_requires_compatible_history_and_list(self):
        self.invoke("add", "Flour", "volume")
        self.invoke("edit", "Flour", "--kind", "weight")
        self.invoke("want", "Flour", 500)
        self.assertIn("does not match", self.unchanged("edit", "Flour", "--kind", "volume"))
        self.invoke("check-off", "Flour")
        self.invoke("log", "Flour", "Shop", 5, 1, "kg")
        self.unchanged("edit", "Flour", "--kind", "count")
        self.assertIn("at least one", self.unchanged("edit", "Flour"))

    def test_archive_filters_views_and_unarchive_restores(self):
        self.invoke("sample")
        self.invoke("archive", "Eggs")
        for command, key in (("list", "products"), ("deals", "deals"), ("estimate", "items")):
            self.assertNotIn("Eggs", [row["name"] for row in self.report(command)[key]])
            self.assertIn("Eggs", [row["name"] for row in self.report(command, "--all")[key]])
            self.assertIn("Eggs (archived)", self.invoke(command, "--all"))
        self.assertEqual(self.report("stats")["spent_cents"], 2597)
        self.assertTrue(self.report("show", "eggs")["product"]["archived"])
        self.invoke("unarchive", "Eggs")
        self.assertEqual(self.report("estimate")["best_cents"], 1448)

    def test_remove_explicitly_cascades_without_id_reuse(self):
        self.invoke("sample")
        for flag in ((), ("--y",)):
            self.unchanged("remove", "oats", *flag, status=2)
        self.invoke("remove", "Oats", "--yes")
        self.assertEqual(self.report("stats")["observations"], 5)
        self.assertEqual(len(self.report("estimate")["items"]), 3)
        self.assertEqual(self.report("add", "Oats", "weight")["product"]["id"], 6)
        self.assertEqual(self.report("show", "Oats")["history"], [])
        self.assertEqual(self.report("log", "Oats", "Shop", 1, 1, "kg")["observation"]["id"], 10)

    def test_unknown_product_errors_are_clear(self):
        for args in (("show", "Rice"), ("edit", "Rice", "--target", 1), ("remove", "Rice", "--yes"),
                     ("log", "Rice", "Store", 1, 1, "kg"), ("check", "Rice", 1, 1, "kg"),
                     ("want", "Rice", 1), ("check-off", "Rice"), ("deals", "--check", "Rice", 1, 1, "kg")):
            self.assertIn("unknown product 'Rice'", self.invoke(*args, status=1))
        self.assertFalse(self.db.exists())

    def test_sample_path_force_and_calendar_bounds(self):
        self.invoke("sample", self.copy)
        self.assertFalse(self.db.exists())
        self.invoke("add", "Tea", "weight")
        self.assertIn("--force", self.unchanged("sample"))
        self.invoke("sample", "--force")
        self.assertEqual(self.db.read_bytes(), self.copy.read_bytes())
        self.db.unlink()
        self.assertIn("calendar", self.invoke("sample", today=date.min, status=1))
        self.assertFalse(self.db.exists())


class PriceTests(PriceLedgerCase):
    def setUp(self):
        super().setUp()
        self.invoke("add", "Oats", "weight", "--target", "0.40")

    def test_log_pack_promo_and_note(self):
        result = self.report("log", "OATS", "  City Shop ", "4.80", 200, "G", "--pack", 6, "--promo",
                             "--date", ago(4), "--note", "member's price")
        self.assertEqual(result["warnings"], [])
        self.assertEqual(result["observation"], {
            "id": 1, "product_id": 1, "store": "City Shop", "price_cents": 480, "quantity": "200", "unit": "g",
            "pack": 6, "base_quantity": "1200", "unit_cents": "40", "promo": True, "date": str(ago(4)),
            "note": "member's price",
        })
        self.assertIn("6 x 200 g", self.invoke("show", "Oats"))

    def test_rejects_bad_pack_values_without_writes(self):
        for command in (("log", "Oats", "Shop"), ("check", "Oats")):
            for args in ((0, 100, "g"), ("1.235", 100, "g"), (1, 100, "mg"), (1, 100, "g", "--pack", "1.5"),
                         (1, 100, "g", "--pack", 0)):
                self.unchanged(*command, *args, status=2)
            for args in ((1, 0, "g"), (1, -1, "g"), (1, "nan", "kg"), (1, 1, "each"), (1, 1, "fl-oz")):
                self.unchanged(*command, *args)
        self.unchanged("log", "Oats", " ", 1, 100, "g", status=2)

    def test_oversized_inputs_fail_before_writing_even_in_json_mode(self):
        huge = "3" * 4400
        args = ("--json", "log", "Oats", "Shop")
        self.assertIn("digits", self.unchanged(*args, 1, huge, "g"))
        self.assertIn("digits", self.unchanged(*args, huge, 1, "g", status=2))
        self.assertIn("digits", self.unchanged(*args, 1, 1, "g", "--pack", huge, status=2))
        self.unchanged("want", "Oats", "0." + "1" * 50)
        self.assertEqual(self.report(*args, 1, "3" * 50, "g")["observation"]["base_quantity"], "3" * 50)

    def test_dates_and_today_are_strict(self):
        args = ("log", "Oats", "Shop", 1, 100, "g")
        self.unchanged(*args, "--date", "20270102", status=2)
        self.assertIn("future", self.unchanged(*args, "--date", ago(-1)))
        self.assertEqual(self.report(*args)["observation"]["date"], str(TODAY))
        self.assertIn("future", self.unchanged("list", today=ago(1)))

    def test_warning_is_nonblocking_and_product_local(self):
        self.invoke("add", "Flour", "weight")
        self.invoke("log", "Flour", "Shop", 1, 450, "g")
        self.invoke("log", "Oats", "Shop", 2, 500, "g")
        result = self.report("log", "Oats", "Shop", 2, 450, "g")
        self.assertIn("shrinkflation", result["warnings"][0])
        self.assertIn("WARNING: Possible shrinkflation", self.invoke("log", "Oats", "Shop", 2, 400, "g"))
        self.assertEqual(self.report("show", "Oats")["product"]["observations"], 3)
        self.assertEqual(self.report("log", "Oats", "Shop", 2, 400, "g")["warnings"], [])

    def test_unit_price_rise_hidden_by_display_rounding(self):
        self.invoke("add", "Water", "volume", "--target", "0.02")
        self.invoke("log", "Water", "Shop", 1, 5, "l")
        shelf = self.report("check", "Water", 1, 4990, "ml")
        self.assertEqual(shelf["unit_cents"], "1000/499")
        self.assertFalse(shelf["target_met"])
        self.assertIn("above $0.02 before rounding", self.invoke("check", "Water", 1, 4990, "ml"))
        logged = self.report("log", "Water", "Shop", 1, 4990, "ml")
        self.assertIn("unit price increased", logged["warnings"][0])
        self.assertIn("both display as $0.02 per 100ml", logged["warnings"][0])
        self.assertIn("above $0.02 before rounding", self.invoke("list"))

    def test_check_without_history_handles_an_inclusive_target(self):
        result = self.report("check", "Oats", 2, 500, "g", "--store", "Shop")
        self.assertEqual((result["store"], result["verdict"], result["target_met"]), ("Shop", "no history", True))
        for field in ("usual_cents", "lowest_cents", "vs_usual_percent", "vs_lowest_percent", "best_store"):
            self.assertIsNone(result[field])
        self.assertIn("no history", self.invoke("check", "Oats", 3, 500, "g"))
        self.assertFalse(self.report("check", "Oats", "2.01", 500, "g")["target_met"])

    def test_check_exact_even_median_percent_and_best_store_read_only(self):
        self.invoke("log", "Oats", "Cheap", 2, 500, "g")
        self.invoke("log", "Oats", "Other", 6, 1, "kg")
        before = self.db.read_bytes()
        result = self.report("check", "Oats", 9, 250, "g", "--pack", 8, "--store", "Shelf")
        self.assertEqual((result["unit_cents"], result["usual_cents"], result["lowest_cents"]), ("45", "50", "40"))
        self.assertEqual((result["vs_usual_percent"], result["vs_lowest_percent"]), ("-10", "12.5"))
        self.assertEqual((result["best_store"], result["verdict"]), ("Cheap", "below usual"))
        self.assertEqual(self.db.read_bytes(), before)

    def test_no_float_drift_at_repeating_price_boundaries(self):
        self.invoke("log", "Oats", "Shop", 1, 300, "g")
        result = self.report("check", "Oats", 3, "0.9", "kg")
        self.assertEqual(result["unit_cents"], "100/3")
        self.assertEqual(result["verdict"], "about usual")
        self.assertEqual(result["vs_lowest_percent"], "0")
        self.assertEqual(self.report("check", "Oats", 1, "300.00000000000000001", "g")["verdict"], "cheapest ever")

    def test_deals_near_low_boundary_and_checked_price(self):
        self.invoke("log", "Oats", "Shop", 1, 100, "g")
        self.invoke("log", "Oats", "Shop", "1.05", 100, "g")
        self.assertTrue(self.report("deals")["deals"][0]["near_low"])
        self.invoke("log", "Oats", "Shop", "1.06", 100, "g")
        self.assertEqual(self.report("deals")["deals"], [])
        before = self.db.read_bytes()
        offer = self.report("deals", "--check", "Oats", 2, 100, "g", "--pack", 2, "--store", "Other")["deals"][0]
        self.assertEqual((offer["source"], offer["store"], offer["unit_cents"]), ("check", "Other", "100"))
        self.assertEqual(self.db.read_bytes(), before)

    def test_deals_target_alone_and_archived_checked_offer(self):
        args = ("deals", "--check", "Oats", 2, 500, "g")
        self.assertTrue(self.report(*args)["deals"][0]["target_met"])
        self.invoke("log", "Oats", "Shop", 1, 500, "g")
        self.invoke("log", "Oats", "Shop", 2, 500, "g")
        self.assertFalse(self.report("deals")["deals"][0]["near_low"])
        self.invoke("archive", "Oats")
        self.assertEqual(self.report(*args)["deals"], [])
        self.assertEqual([row["source"] for row in self.report(*args, "--all")["deals"]], ["last", "check"])

    def test_deals_rejects_invalid_checked_values(self):
        for args in (("--store", "X"), ("--pack", 2), ("--check", "Oats", 0, 100, "g"),
                     ("--check", "Oats", 2, 100, "ml"), ("--check", "Oats", 2, 0, "g")):
            self.unchanged("deals", *args)


class ReportTests(PriceLedgerCase):
    def test_list_uses_normalized_median_low_and_latest_target(self):
        self.invoke("sample")
        products = self.report("list")["products"]
        self.assertEqual([row["name"] for row in products], ["Apples", "Eggs", "Milk", "Oats", "Seltzer"])
        oats = products[3]
        self.assertEqual((oats["observations"], oats["usual_cents"], oats["lowest_cents"], oats["last_cents"]),
                         (4, "49", "40", "54"))
        self.assertEqual((oats["lowest_store"], oats["lowest_date"], oats["target_met"]), ("Market", str(ago(95)), False))
        self.assertEqual([row["target_met"] for row in products], [None, True, True, False, None])

    def test_show_backdated_and_same_day_log_order_and_tied_lows(self):
        self.invoke("add", "Milk", "volume")
        self.invoke("log", "Milk", "Store", 2, 1, "l")
        self.invoke("log", "Milk", "Other", 1, 500, "ml")
        self.invoke("log", "Milk", "Earlier", 3, 1, "l", "--date", ago(3))
        result = self.report("show", "Milk")
        self.assertEqual([row["id"] for row in result["history"]], [2, 1, 3])
        self.assertEqual(result["product"]["lowest_store"], "Other")
        self.assertEqual(result["product"]["last_store"], "Other")
        self.assertEqual(result["product"]["usual_cents"], "20")
        self.assertEqual(self.report("check", "Milk", 2, 1, "l")["best_store"], "Other")

    def test_store_summaries_casefold_and_count_cheapest_ties_once(self):
        self.invoke("add", "Tea", "weight")
        for store, price in (("Straße", 3), (" STRASSE ", 3), ("strasse", 5), ("Other", 3)):
            self.invoke("log", "Tea", store, price, 100, "g")
        self.invoke("add", "Juice", "volume")
        self.invoke("log", "Juice", "Other", 2, 1, "l")
        self.invoke("log", "Juice", "Straße", 3, 1, "l")
        shops = self.report("stores")["stores"]
        self.assertEqual([(row["products"], row["observations"], row["cheapest"]) for row in shops], [(2, 2, 2), (2, 4, 1)])
        summary = self.report("show", "Tea")["stores"][1]
        self.assertEqual((summary["observations"], summary["usual_cents"], summary["lowest_cents"], summary["last_cents"]),
                         (3, "300", "300", "500"))

    def test_trend_windows_include_days_zero_to_89_and_90_to_179(self):
        self.invoke("add", "Tea", "weight")
        for days, price in ((0, 4), (89, 5), (90, 2), (179, 4), (180, 9)):
            self.invoke("log", "Tea", "Shop", price, 100, "g", "--date", ago(days))
        self.assertEqual(self.report("show", "Tea")["trend"],
                         {"recent_cents": "450", "earlier_cents": "300", "change_percent": "50"})
        self.assertIn("+50.00%", self.invoke("show", "Tea"))

    def test_search_matches_metadata_and_observations_including_archives(self):
        self.invoke("sample")
        self.invoke("archive", "Oats")
        for term in ("oAT", "MILL", "panTRY", "instant", "Coupon"):
            matches = self.report("search", term)["products"]
            self.assertEqual([row["name"] for row in matches], ["Oats"])
        self.assertEqual(matches[0]["matching_observations"][0]["note"], "Loyalty coupon")
        self.assertIn("Loyalty coupon", self.invoke("search", "LOYALTY"))
        self.assertEqual([row["name"] for row in self.report("search", "corner")["products"]], ["Eggs", "Milk", "Oats"])

    def test_single_observation_in_every_view(self):
        self.invoke("add", "Eggs", "count")
        self.invoke("log", "Eggs", "Farm", "3.60", 12, "count")
        self.invoke("want", "Eggs", 2, "packs")
        row = self.report("list")["products"][0]
        self.assertEqual([row[key] for key in ("usual_cents", "last_cents", "lowest_cents")], ["30"] * 3)
        self.assertIsNone(self.report("show", "Eggs")["trend"]["change_percent"])
        self.assertEqual(self.report("stores")["stores"][0]["cheapest"], 1)
        self.assertEqual(self.report("deals")["deals"][0]["unit_cents"], "30")
        self.assertEqual(self.report("stats")["savings_cents"], 0)
        self.assertEqual(self.report("estimate")["usual_cents"], 720)
        self.assertEqual(self.report("search", "farm")["products"][0]["observations"], 1)
        for price, expected in (("0.29", "cheapest ever"), ("0.30", "about usual"), ("0.31", "most expensive")):
            self.assertEqual(self.report("check", "Eggs", price, 1, "each")["verdict"], expected)

    def test_no_history_preserves_target_but_has_no_last_status(self):
        self.invoke("add", "Rice", "weight", "--target", "0.20")
        result = self.report("show", "Rice")
        self.assertEqual((result["history"], result["stores"]), ([], []))
        for key in ("lowest_store", "lowest_date", "usual_cents", "last_cents", "target_met"):
            self.assertIsNone(result["product"][key])
        self.assertEqual(result["product"]["target_cents"], 20)
        self.assertEqual(self.report("deals")["deals"], [])

    def test_all_read_commands_are_read_only_and_human_readable(self):
        self.invoke("sample")
        before = self.db.read_bytes()
        with patch.object(os, "replace", side_effect=AssertionError("unexpected write")):
            for args, expected in ((("list",), "LOW DATE"), (("show", "Oats"), "Smaller bag"),
                                   (("check", "Oats", "3.15", 750, "g"), "-14.29%"), (("stores",), "CHEAPEST"),
                                   (("deals",), "near low"), (("search", "COUPON"), "Loyalty coupon"),
                                   (("estimate",), "Known items: 3/4"), (("stats",), "Estimated savings: $1.36")):
                self.assertIn(expected, self.invoke(*args))
                self.assertEqual(self.report(*args)["as_of"], str(TODAY))
        self.assertEqual(self.db.read_bytes(), before)


class StatsTests(PriceLedgerCase):
    def test_stats_singular_counts_and_stale_window(self):
        self.invoke("add", "Rice", "weight")
        self.invoke("log", "Rice", "Shop", 1, 100, "g", "--date", ago(1))
        text = self.invoke("stats", "--stale-days", 1)
        self.assertIn("1 product, 1 observation, 1 store\n", text)
        self.assertIn("Stale (1 day): Rice", text)
        self.invoke("log", "Rice", "Market", 1, 100, "g")
        self.assertIn("1 product, 2 observations, 2 stores", self.invoke("stats"))

    def test_spend_savings_use_total_quantity_not_pack_price_comparison(self):
        self.invoke("add", "Water", "volume")
        self.invoke("log", "Water", "Shop", 3, 1, "l")
        self.invoke("log", "Water", "Shop", 4, 500, "ml", "--pack", 4, "--promo")
        self.invoke("log", "Water", "Shop", 2, 500, "ml")
        result = self.report("stats")
        self.assertEqual(result["spent_cents"], 900)
        self.assertEqual(result["savings_cents"], 200)

    def test_savings_round_once_across_products_and_count_units(self):
        for name in ("Rolls", "Bags"):
            self.invoke("add", name, "count")
            self.invoke("log", name, "Shop", "1.00", 3, "each")
            self.invoke("log", name, "Shop", "1.01", 3, "each")
        self.assertEqual(self.report("stats")["savings_cents"], 1)

    def test_categories_include_unpriced_products_and_casefold(self):
        self.invoke("sample")
        self.invoke("add", "Butter", "weight", "--category", "DAIRY")
        result = self.report("stats")
        self.assertEqual((result["products"], result["stores"], result["observations"]), (6, 3, 9))
        self.assertEqual(result["categories"][0]["products"], 3)
        self.assertEqual(result["categories"][0]["spent_cents"], 1268)
        self.assertEqual(result["categories"][-1], {"category": "Produce", "products": 1, "observations": 0, "spent_cents": 0})

    def test_biggest_rises_and_falls_sort_by_percentage(self):
        for name, price in (("A", 3), ("B", 4), ("C", 1), ("D", "1.50"), ("E", 2)):
            self.invoke("add", name, "count")
            self.invoke("log", name, "Store", 2, 1, "each", "--date", ago(90))
            self.invoke("log", name, "Store", price, 1, "each")
        result = self.report("stats")
        self.assertEqual([(row["name"], row["change_percent"]) for row in result["rises"]], [("B", "100"), ("A", "50")])
        self.assertEqual([(row["name"], row["change_percent"]) for row in result["falls"]], [("C", "-50"), ("D", "-25")])

    def test_stale_cutoff_inclusive_never_seen_and_archived(self):
        self.invoke("sample")
        self.assertEqual(self.report("stats", "--stale-days", 5)["stale"], ["Apples", "Oats", "Seltzer"])
        self.invoke("archive", "Apples")
        self.assertEqual(self.report("stats", "--stale-days", 6)["stale"], ["Seltzer"])


class ShoppingTests(PriceLedgerCase):
    def test_single_pack_display_preserves_stored_quantity_and_unit(self):
        self.invoke("add", "Rice", "weight")
        self.assertEqual(self.invoke("want", "Rice", 1, "packs"), "listed Rice: 1 pack\n")
        self.assertIn("1 pack ", self.invoke("estimate"))
        self.invoke("want", "Rice", "01.0", "packs")
        item = self.report("estimate")["items"][0]
        self.assertEqual((item["quantity"], item["unit"]), ("01.0", "packs"))
        self.assertEqual(self.invoke("check-off", "Rice"), "checked off Rice: 1 pack\n")
        self.assertIn("2 packs", self.invoke("want", "Rice", 2, "packs"))

    def test_want_defaults_to_base_units_and_replaces_quantity(self):
        for name, kind, unit in (("Oats", "weight", "g"), ("Milk", "volume", "ml"), ("Eggs", "count", "each")):
            self.invoke("add", name, kind)
            self.assertEqual(self.report("want", name, 3)["item"]["unit"], unit)
        self.invoke("want", "oats", "1.5", "kg")
        items = self.report("estimate")["items"]
        self.assertEqual(len(items), 3)
        self.assertEqual(items[-1]["base_quantity"], "1500")

    def test_estimate_uses_each_products_best_and_median(self):
        self.invoke("sample")
        estimate = self.report("estimate")
        self.assertEqual((estimate["best_cents"], estimate["usual_cents"]), (1448, 1674))
        self.assertEqual(estimate["missing"], ["Apples"])
        self.assertEqual([row["best_store"] for row in estimate["items"]], [None, "Corner", "Market", "Market"])
        self.assertEqual([row["usual_cents"] for row in estimate["items"]], [None, 324, 860, 490])

    def test_store_subtotals_use_store_low_and_report_uncovered_items(self):
        self.invoke("sample")
        self.invoke("want", "Seltzer", 1, "packs")
        stores = self.report("estimate")["stores"]
        self.assertEqual(stores[0], {"store": "Corner", "total_cents": 1748, "covered": 3, "missing": ["Apples", "Seltzer"]})
        self.assertEqual(stores[1]["total_cents"], 1520)
        self.assertEqual(stores[2], {"store": "Warehouse", "total_cents": 396, "covered": 1,
                                    "missing": ["Apples", "Eggs", "Milk", "Oats"]})

    def test_packs_follow_latest_size_even_if_cheapest_pack_differs(self):
        self.invoke("add", "Juice", "volume")
        self.invoke("want", "Juice", 2, "packs")
        self.invoke("log", "Juice", "Shop", 6, 250, "ml", "--pack", 6)
        self.invoke("log", "Juice", "SHOP", 3, 1, "l", "--date", ago(1))
        result = self.report("estimate")
        self.assertEqual(result["items"][0]["base_quantity"], "3000")
        self.assertEqual((result["best_cents"], result["usual_cents"]), (900, 1050))
        self.assertEqual(len(result["stores"]), 1)
        self.invoke("log", "Juice", "Other", 2, 500, "ml")
        self.assertEqual(self.report("estimate")["best_cents"], 300)

    def test_unpriced_packs_flagged_no_invented_size_or_price(self):
        self.invoke("add", "Tea", "weight", "--target", "0.95")
        self.invoke("want", "Tea", 1, "packs")
        result = self.report("estimate")
        self.assertEqual((result["best_cents"], result["usual_cents"], result["stores"]), (0, 0, []))
        self.assertEqual(result["missing"], ["Tea"])
        self.assertTrue(result["items"][0]["missing"])
        for field in ("base_quantity", "best_cents", "usual_cents"):
            self.assertIsNone(result["items"][0][field])
        self.assertIn("no history", self.invoke("estimate"))

    def test_basket_rounds_once_not_sum_of_rounded_rows(self):
        for name in ("A", "B", "C"):
            self.invoke("add", name, "count")
            self.invoke("log", name, "Shop", 1, 3, "each")
            self.invoke("want", name, 1)
        result = self.report("estimate")
        self.assertEqual([row["best_cents"] for row in result["items"]], [33, 33, 33])
        self.assertEqual((result["best_cents"], result["usual_cents"], result["stores"][0]["total_cents"]), (100, 100, 100))

    def test_bad_quantities_do_not_replace_list_entry(self):
        self.invoke("sample")
        for args in (("Eggs", "1.25"), ("Milk", 0), ("Oats", 1, "ml"), ("Milk", "1.5", "packs"), ("Eggs", -1, "packs")):
            self.unchanged("want", *args)
        self.unchanged("want", "Oats", 1, "bag", status=2)

    def test_check_off_and_confirmed_clear_preserve_history(self):
        self.invoke("sample")
        self.invoke("check-off", "apples")
        self.assertIn("not on the shopping list", self.unchanged("check-off", "Apples"))
        self.invoke("archive", "Eggs")
        self.unchanged("clear", status=2)
        self.assertEqual(self.report("clear", "--yes"), {"cleared": 3})
        self.assertEqual(self.report("estimate", "--all")["items"], [])
        self.assertEqual(self.report("stats")["observations"], 9)


class StorageTests(PriceLedgerCase):
    def invalid(self, data, message="invalid database"):
        self.db.write_text(json.dumps(data), encoding="utf-8")
        self.assertIn(message, self.unchanged("sample", "--force"))

    def test_missing_path_empty_and_valid_empty_sample_destination(self):
        empty = load_database(self.db, TODAY)
        self.assertEqual(empty, Database())
        write_database(self.db, empty, TODAY)
        self.assertEqual(self.data(), {"version": 1, "next_product_id": 1, "next_observation_id": 1,
                                       "products": [], "observations": [], "shopping": []})
        self.invoke("sample")
        self.assertEqual(load_database(self.db, TODAY), sample_database(TODAY))

    def test_atomic_replace_uses_complete_file_beside_destination(self):
        replace_file = os.replace
        seen = []

        def check(source, target):
            self.assertEqual(Path(target), self.db)
            self.assertEqual(Path(source).parent, self.db.parent)
            self.assertEqual(load_database(Path(source), TODAY), sample_database(TODAY))
            seen.append(source)
            replace_file(source, target)

        with patch.object(os, "replace", side_effect=check), patch.object(os, "fsync", wraps=os.fsync) as sync:
            self.invoke("sample")
        sync.assert_called_once()
        self.assertEqual(len(seen), 1)
        self.assertFalse(Path(seen[0]).exists())

    def test_io_failures_preserve_original_and_clean_temporary_file(self):
        self.invoke("sample")
        for operation in ("replace", "fsync"):
            with patch.object(os, operation, side_effect=OSError("disk error")):
                self.assertIn("disk error", self.unchanged("add", "Rice", "weight"))
                self.invoke("sample", self.copy, status=1)
                self.assertEqual(list(self.base.iterdir()), [self.db])

    def test_direct_write_checks_current_file_and_proposed_snapshot(self):
        self.db.write_bytes(b"not valid")
        with self.assertRaisesRegex(ValueError, "invalid database"):
            write_database(self.db, Database(), TODAY)
        self.assertEqual(self.db.read_bytes(), b"not valid")
        self.db.unlink()
        sample = sample_database(TODAY)
        for database in (Database(next_product_id=0), Database(shopping={1: ShoppingItem(1, "2", "packs")}),
                         replace(sample, products={2: sample.products[1]}),
                         replace(sample, observations={2: sample.observations[1]}),
                         replace(sample, shopping={2: sample.shopping[1]})):
            with self.assertRaises(ValueError):
                write_database(self.db, database, TODAY)
        self.assertFalse(self.db.exists())

    def test_corrupt_bytes_and_duplicate_keys_never_overwritten(self):
        self.invoke("sample")
        valid = self.db.read_bytes()
        for contents in (b"", b"\x80", b"{", b"[" * 1500, valid + b"junk",
                         valid.replace(b'"version":', b'"version": 1, "version":'),
                         valid.replace(b'"id": 1', b'"id": 1, "id": 1')):
            with self.subTest(prefix=contents[:16]):
                self.db.write_bytes(contents)
                self.assertIn("invalid database", self.unchanged("add", "Rice", "weight"))
                self.unchanged("sample", "--force")

    def test_version_envelope_and_counters(self):
        valid = sample_database(TODAY).snapshot()
        for data in ([], None, {}, {"version": 1}, {**valid, "extra": []}):
            self.invalid(data)
        for key, bad in (("version", [2, True, 1.0, "1"]), ("products", [None]), ("observations", [{}]),
                         ("shopping", ["shopping"]), ("next_product_id", [0, 5, 6.0, True]),
                         ("next_observation_id", [9, "10", False])):
            for value in bad:
                with self.subTest(key=key, value=value):
                    self.invalid({**valid, key: value})

    def test_records_must_have_exact_fields_and_types(self):
        valid = sample_database(TODAY).snapshot()
        for section, changes in (("products", [{"id": False}, {"archived": "false"}, {"target_cents": 1.5}, {"kind": []}]),
                                 ("observations", [{"store": " "}, {"promo": 0}, {"date": "20261231"}, {"price_cents": 0},
                                                   {"product_id": True}, {"unit": {}}, {"pack": False}, {"quantity": 500}]),
                                 ("shopping", [{"quantity": "0"}, {"unit": []}, {"product_id": "1"}])):
            first, *others = valid[section]
            for row in [None, {}, {**first, "extra": 1}, *[{**first, **change} for change in changes]]:
                with self.subTest(section=section, row=row):
                    self.invalid({**valid, section: [row, *others]})

    def test_duplicate_ids_items_and_product_names(self):
        valid = sample_database(TODAY).snapshot()
        for section in ("products", "observations", "shopping"):
            self.invalid({**valid, section: [*valid[section], valid[section][0]]}, "duplicate")
        valid["products"][1].update(name="OATS", archived=True)
        self.invalid(valid, "duplicate product name")

    def test_orphans_kind_mismatch_and_future_dates(self):
        valid = sample_database(TODAY).snapshot()
        for section in ("observations", "shopping"):
            first, *others = valid[section]
            for changes, message in (({"product_id": 88}, "unknown product"), ({"unit": "ml"}, "does not match")):
                self.invalid({**valid, section: [{**first, **changes}, *others]}, message)
        valid["observations"][0]["date"] = str(ago(-1))
        self.invalid(valid, "future")

    def test_database_and_export_symlinks_are_refused(self):
        self.invoke("sample")
        original = self.db.read_bytes()
        for destination in (self.db, self.base / "missing"):
            self.copy.symlink_to(destination)
            self.assertIn("symlink", self.invoke("list", db=self.copy, status=1))
            self.assertIn("symlink", self.invoke("sample", self.copy, "--force", status=1))
            self.assertIn("symlink", self.invoke("export", self.copy, "--force", status=1))
            self.assertTrue(self.copy.is_symlink())
            self.copy.unlink()
        self.assertEqual(self.db.read_bytes(), original)

    def test_missing_parent_and_directory_instead_of_database(self):
        self.invoke("sample", self.base / "missing" / "prices.json", status=1)
        self.invoke("list", db=self.base, status=1)
        self.assertEqual(list(self.base.iterdir()), [])


class CsvTests(PriceLedgerCase):
    def rows(self):
        with self.csv.open(encoding="utf-8", newline="") as handle:
            return list(csv.DictReader(handle))

    def write_rows(self, rows, header=CSV_FIELDS):
        with self.csv.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=header)
            writer.writeheader()
            writer.writerows(rows)

    def exported_sample(self):
        self.invoke("sample", self.copy)
        self.invoke("export", self.csv, db=self.copy)
        return self.rows()

    def round_trip(self):
        other_csv = self.base / "copy.csv"
        self.invoke("export-csv", self.csv)
        self.invoke("import-csv", self.csv, db=self.copy)
        self.invoke("export", other_csv, db=self.copy)
        self.assertEqual(self.copy.read_bytes(), self.db.read_bytes())
        self.assertEqual(self.csv.read_bytes(), other_csv.read_bytes())

    def test_lossless_csv_archives_metadata_multiline_promo_and_shopping(self):
        self.invoke("sample")
        self.invoke("edit", "Milk", "--notes", '✓ café, "1"\r\n2\tend', "--brand", "Dairy, Inc.")
        self.invoke("log", "Milk", "Crème", "3.25", "3.250", "fl-oz", "--pack", 4, "--promo", "--note", "one\ntwo")
        self.invoke("archive", "Milk")
        self.invoke("remove", "Oats", "--yes")
        self.round_trip()
        self.assertEqual(self.report("estimate", "--all"), self.report("estimate", "--all", db=self.copy))

    def test_deleted_ids_and_empty_snapshot_round_trip(self):
        self.invoke("add", "Milk", "volume")
        self.invoke("log", "Milk", "Shop", 2, 1, "l")
        self.invoke("remove", "Milk", "--yes")
        self.round_trip()
        self.assertEqual([row["type"] for row in self.rows()], ["counters"])
        self.assertEqual(self.data()["next_observation_id"], 2)

    def test_large_notes_and_csv_field_size_limit_restored(self):
        limit = csv.field_size_limit()
        self.invoke("add", "Milk", "volume", "--notes", "é" * (limit + 1))
        self.round_trip()
        self.assertEqual(csv.field_size_limit(), limit)

    def test_append_bom_reordered_header_rows_and_sparse_ids(self):
        rows = self.exported_sample()
        self.invoke("add", "Coffee", "weight")
        self.invoke("log", "Coffee", "Cafe", 2, 1, "kg")
        for row in rows:
            for key in ("id", "product_id", "next_product_id", "next_observation_id"):
                if row[key]:
                    row[key] = str(int(row[key]) + 10)
        self.write_rows(reversed(rows), tuple(reversed(CSV_FIELDS)))
        self.assertEqual(self.report("import", self.csv), {"imported": 5})
        data = self.data()
        self.assertEqual([row["id"] for row in data["products"]], [1, 11, 12, 13, 14, 15])
        self.assertEqual((data["next_product_id"], data["next_observation_id"]), (16, 20))
        self.assertEqual(self.report("show", "Oats")["product"]["observations"], 4)

    def test_smaller_csv_counters_never_move_ids_backwards(self):
        self.invoke("sample")
        self.invoke("export", self.csv, db=self.copy)
        before = self.db.read_bytes()
        self.invoke("import", self.csv)
        self.assertEqual(before, self.db.read_bytes())

    def test_conflicting_ids_and_casefolded_names_abort_merge(self):
        rows = self.exported_sample()
        self.invoke("add", "OATS", "weight")
        self.assertIn("duplicate keys", self.unchanged("import", self.csv))
        rows[0]["id"] = "10"
        for row in rows:
            if row["product_id"] == "1":
                row["product_id"] = "10"
        rows[-1]["next_product_id"] = "11"
        self.write_rows(rows)
        self.assertIn("duplicate product name", self.unchanged("import", self.csv))

    def test_csv_cannot_attach_history_or_list_to_existing_destination(self):
        rows = self.exported_sample()
        self.invoke("add", "Oats", "weight")
        for kind in ("observation", "item"):
            child = next(row for row in rows if row["type"] == kind)
            self.write_rows([child, rows[-1]])
            self.assertIn("unknown product id", self.unchanged("import", self.csv))

    def test_late_invalid_record_rejects_valid_prefix_without_partial_write(self):
        rows = self.exported_sample()
        write_database(self.db, Database(), TODAY)
        for kind, changes in (("product", {"archived": "yes"}), ("product", {"target_cents": "0"}),
                              ("observation", {"promo": "1"}), ("observation", {"price_cents": "2.5"}),
                              ("observation", {"unit": "ml"}), ("observation", {"date": str(ago(-1))}),
                              ("observation", {"pack": "0"}), ("item", {"quantity": "-2"}),
                              ("item", {"note": "not allowed"}), ("item", {"unit": "each"})):
            row = next(row for row in rows if row["type"] == kind)
            with self.subTest(kind=kind, changes=changes):
                self.write_rows([other for other in rows if other is not row] + [{**row, **changes}])
                self.assertIn("CSV line", self.unchanged("import", self.csv))

    def test_bad_counters_duplicate_records_and_unknown_types(self):
        rows = self.exported_sample()
        for batch in (rows[:-1], [*rows, rows[-1]], [*rows, rows[0]], [*rows, rows[-2]],
                      [*rows[:-1], {**rows[-1], "next_observation_id": "9"}], [*rows, {"type": "receipt"}]):
            self.write_rows(batch)
            self.invoke("import", self.csv, status=1)
            self.assertFalse(self.db.exists())

    def test_bad_header_width_quoting_and_encoding(self):
        self.invoke("sample")
        header = ",".join(CSV_FIELDS).encode() + b"\r\n"
        for contents in (b"", b"type,id\n", header.replace(b"name,", b"id,"), header + b"product,1\n",
                         header + b'product,"unclosed', header + b"\xff", header + b"," * len(CSV_FIELDS)):
            with self.subTest(contents=contents[-12:]):
                self.csv.write_bytes(contents)
                self.assertIn("CSV", self.unchanged("import", self.csv))

    def test_export_cannot_target_database_or_hard_link_even_with_force(self):
        self.assertIn("database", self.invoke("export", self.db, "--force", status=1))
        self.assertFalse(self.db.exists())
        self.invoke("sample")
        self.csv.hardlink_to(self.db)
        for path in (self.db, self.csv):
            self.assertIn("database", self.unchanged("export", path, "--force"))

    def test_export_force_and_atomic_failure(self):
        self.invoke("sample")
        self.csv.write_bytes(b"previous")
        self.assertIn("--force", self.unchanged("export", self.csv))
        with patch.object(os, "replace", side_effect=OSError("disk error")):
            self.assertIn("disk error", self.unchanged("export", self.csv, "--force"))
        self.assertEqual(set(self.base.iterdir()), {self.db, self.csv})
        self.assertEqual(self.csv.read_bytes(), b"previous")
        self.invoke("export", self.csv, "--force")
        self.assertEqual(self.rows()[-1]["type"], "counters")
