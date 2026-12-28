import csv
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from shelflife.cli import main


TODAY = date(2026, 12, 28)


def days_ago(days):
    return (TODAY - timedelta(days=days)).isoformat()


def ids(rows):
    return [row["id"] for row in rows]


class ShelfLifeCase(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(sandbox.cleanup)
        self.base = Path(sandbox.name)
        self.db = self.base / "stock.json"
        self.csv = self.base / "items.csv"

    def invoke(self, *arguments, status=0):
        output = io.StringIO()
        errors = io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            try:
                result = main(["--db", str(self.db), *map(str, arguments)])
            except SystemExit as error:
                result = error.code
        self.assertEqual(result, status, output.getvalue() + errors.getvalue())
        if status:
            self.assertEqual(output.getvalue(), "")
            self.assertIn("shelflife", errors.getvalue())
            self.assertNotIn("Traceback", errors.getvalue())
            return errors.getvalue()
        self.assertEqual(errors.getvalue(), "")
        return output.getvalue()

    def report(self, *arguments):
        return json.loads(self.invoke("--today", TODAY, *arguments, "--json"))

    def add(self, name="Milk", *arguments):
        return self.invoke("add", name, "--today", TODAY, *arguments)

    def item(self, item_id=1):
        return self.report("show", item_id)["item"]

    def data(self):
        return json.loads(self.db.read_text(encoding="utf-8"))


class ItemTests(ShelfLifeCase):
    def test_missing_database_reads_empty_without_creating_it(self):
        self.assertIn("No matching items", self.invoke("list"))
        for command in ("list", "use-first", "shopping"):
            self.assertEqual(self.report(command), {"as_of": str(TODAY), "items": []})
        self.assertFalse(self.db.exists())

    def test_default_item_uses_local_date(self):
        with patch("shelflife.cli.date") as clock:
            clock.today.return_value = date(2024, 2, 29)
            self.assertEqual(self.invoke("add", " Rice "), "added item 1\n")
        self.assertEqual(self.data(), {"version": 1, "next_id": 2, "items": [{
            "id": 1, "name": "Rice", "location": "pantry", "category": "", "quantity": "1", "unit": "pcs",
            "expiry": None, "opened": None, "use_within_days": None, "price": None, "low_threshold": None,
            "added": "2024-02-29", "note": "", "status": "active", "history": [],
        }]})

    def test_json_before_command_and_explicit_fields(self):
        result = self.invoke("--json", "add", "--name", " Crème ", "--location", "Cold Room ",
                             "--category", " Dairy ", "--quantity", "01.500", "--unit", "L", "--price", "2.30",
                             "--low-threshold", ".50", "--added", "2026-12-21", "--note", "Top shelf")
        self.assertEqual(json.loads(result), {"added": 1})
        self.assertEqual(self.item(), {
            "id": 1, "name": "Crème", "location": "cold room", "category": "Dairy", "quantity": "1.5",
            "unit": "L", "price": "2.3", "low_threshold": "0.5", "added": "2026-12-21", "note": "Top shelf",
            "expiry": None, "opened": None, "use_within_days": None, "status": "active", "history": [],
            "effective_expiry": None, "days_left": None,
        })
        self.assertIn("Note: Top shelf", self.invoke("show", 1))

    def test_update_changes_only_named_fields(self):
        self.add("Milk", "--qty", 3, "--price", 4, "--category", "Dairy")
        self.invoke("use", 1, "--qty", 1, "--date", TODAY)
        self.invoke("update", 1, "--name", "Whole milk", "--unit", "L", "--location", "Fridge", "--note", "A")
        row = self.item()
        self.assertEqual((row["name"], row["unit"], row["location"], row["note"]), ("Whole milk", "L", "fridge", "A"))
        self.assertEqual((row["price"], row["quantity"], row["category"]), ("4", "2", "Dairy"))
        self.assertEqual(row["history"], [{"date": str(TODAY), "kind": "used", "quantity": "1"}])

    def test_update_clears_optional_fields(self):
        self.add("Milk", "--expiry", TODAY, "--opened", TODAY, "--use-within", 3, "--price", 0,
                 "--low-threshold", 0, "--category", "Dairy", "--note", "sale")
        self.assertEqual(self.item()["price"], "0")
        self.invoke("update", 1, "--expiry", "", "--opened", "", "--use-within", "", "--price", "",
                    "--low-threshold", "", "--category", "", "--note", "")
        row = self.item()
        for key in ("effective_expiry", "expiry", "opened", "use_within_days", "price", "low_threshold"):
            self.assertIsNone(row[key])
        self.assertEqual((row["category"], row["note"]), ("", ""))

    def test_delete_removes_history_but_does_not_reuse_id(self):
        self.add()
        self.invoke("waste", 1, "--date", TODAY)
        self.assertEqual(self.invoke("delete", 1), "deleted item 1\n")
        self.assertEqual(self.data()["next_id"], 2)
        self.assertEqual(self.add(), "added item 2\n")
        self.assertEqual(self.report("stats")["periods"]["all"]["by_unit"], {})

    def test_unknown_ids_never_write(self):
        for args in (("show", 3), ("delete", 3), ("update", 3, "--name", "Tea"), ("use", 3), ("waste", 3), ("open", 3)):
            self.assertIn("no item with id 3", self.invoke(*args, status=1))
        self.assertFalse(self.db.exists())

    def test_required_arguments_and_numbers(self):
        for args in ((), ("add",), ("add", " "), ("add", "Eggs", "--unit", ""), ("add", "Eggs", "--location", "  "),
                     ("show", 0), ("update", 1), ("open", 1, "--use-within", 0), ("use-first", "--limit", 0),
                     ("expiring", "--days", -1), ("list", "--status", "lost"), ("sample", "--for")):
            with self.subTest(args=args):
                self.invoke(*args, status=2)
        self.assertFalse(self.db.exists())

    def test_dates_are_strict_for_all_date_inputs(self):
        for args in (("add", "Rice", "--expiry", "2026-02-29"), ("add", "Rice", "--opened", "20260201"),
                     ("update", 1, "--added", "2026-1-1"), ("open", 1, "--date", "2026-W51-1"),
                     ("use", 1, "--date", "2026-10-32"), ("stats", "--today", "yesterday"),
                     ("expiring", "--today", "2026-12-28T00:00:00")):
            with self.subTest(args=args):
                self.invoke(*args, status=2)
        self.assertFalse(self.db.exists())

    def test_decimal_arguments_reject_nonfinite_negative_exponents_and_zero_quantity(self):
        for flag in ("--qty", "--price", "--low-threshold"):
            for value in ("NaN", "Infinity", "-1", "1e4", "", "1,000"):
                with self.subTest(flag=flag, value=value):
                    self.invoke("add", "Rice", flag, value, status=2)
        self.invoke("add", "Eggs", "--qty", "0.0", status=2)
        for command in ("use", "waste"):
            self.invoke(command, 1, "--qty", 0, status=2)
        self.assertFalse(self.db.exists())


class ExpiryTests(ShelfLifeCase):
    def test_open_uses_preconfigured_interval_and_today_override(self):
        self.add("Milk", "--use-within", 2, "--expiry", "2027-01-09")
        self.assertEqual(self.item()["effective_expiry"], "2027-01-09")
        self.invoke("open", 1, "--today", TODAY)
        row = self.item()
        self.assertEqual((row["opened"], row["effective_expiry"], row["days_left"]), (str(TODAY), "2026-12-30", 2))

    def test_earlier_printed_expiry_wins(self):
        self.add("Milk", "--expiry", TODAY, "--use-within", 1)
        self.invoke("open", 1, "--date", days_ago(2), "--use-within", 10)
        self.assertEqual(self.item()["use_within_days"], 10)
        self.assertEqual(self.item()["effective_expiry"], str(TODAY))

    def test_open_only_and_leap_day_without_printed_expiry(self):
        self.add("Hummus", "--opened", "2024-02-27")
        self.assertIsNone(self.item()["effective_expiry"])
        self.invoke("update", 1, "--use-within-days", 2)
        self.assertEqual(self.item()["effective_expiry"], "2024-02-29")

    def test_open_twice_and_calendar_overflow_are_non_mutating(self):
        self.add("Juice", "--opened", TODAY)
        before = self.db.read_bytes()
        self.assertIn("already open", self.invoke("open", 1, status=1))
        self.assertIn("calendar", self.invoke("update", 1, "--opened", "9999-12-31", "--use-within", 1, status=1))
        self.invoke("add", "Rice", "--use-within", 10**15, status=1)
        self.assertEqual(self.db.read_bytes(), before)

    def test_list_and_use_first_sorted_by_effective_date_then_id_undated_last(self):
        self.add("Rice")
        self.add("Peas", "--expiry", days_ago(-2))
        self.add("Milk", "--expiry", days_ago(-20), "--opened", days_ago(5), "--use-within", 3)
        self.add("Bread", "--expiry", days_ago(-2))
        self.add("Eggs", "--expiry", "9999-12-31")
        for command in ("list", "use-first"):
            rows = self.report(command)["items"]
            self.assertEqual(ids(rows), [3, 2, 4, 5, 1])
            self.assertEqual(rows[0]["days_left"], -2)
            self.assertIsNone(rows[-1]["days_left"])

    def test_status_filter_and_limit_after_excluding_finished_items(self):
        self.add("Peas", "--expiry", days_ago(8))
        self.add("Rice")
        self.add("Milk", "--expiry", TODAY)
        self.invoke("use", 1)
        self.assertEqual(ids(self.report("list")["items"]), [3, 2])
        self.assertEqual(ids(self.report("list", "--status", "all")["items"]), [1, 3, 2])
        self.assertEqual(ids(self.report("list", "--status", "used")["items"]), [1])
        self.assertEqual(ids(self.report("use-first", "--limit", 1)["items"]), [3])

    def test_case_insensitive_filters_and_substring_search(self):
        self.add("Cow milk", "--location", "FRIDGE", "--category", "Dairy", "--note", "Use for cake")
        self.add("Milk powder", "--category", "Dairy")
        self.add("Juice", "--location", "fridge")
        rows = self.report("list", "--location", " FrIDGE ", "--category", "dAirY", "--search", "CAk")["items"]
        self.assertEqual(ids(rows), [1])
        for term in ("MilK", "air"):
            self.assertEqual(ids(self.report("list", "--search", term)["items"]), [1, 2])

    def test_expiring_includes_both_ends_and_omits_finished_and_undated(self):
        for offset in (1, 0, -1, -7, -8, 5):
            self.add("Eggs", "--expiry", days_ago(offset))
        self.add("Tea")
        self.add("Cheese", "--expiry", TODAY)
        self.invoke("waste", 8)
        result = self.report("expiring")
        self.assertEqual((result["as_of"], result["days"]), (str(TODAY), 7))
        self.assertEqual(ids(result["expired"]), [6, 1])
        self.assertEqual(ids(result["today"]), [2])
        self.assertEqual(ids(result["within"]), [3, 4])

    def test_expiring_zero_days_and_subcommand_today_override(self):
        self.add("Milk", "--opened", days_ago(3), "--use-within", 2)
        self.add("Tea", "--expiry", TODAY)
        result = self.report("expiring", "--days", 0, "--today", days_ago(1))
        self.assertEqual(ids(result["today"]), [1])
        self.assertEqual(result["within"], [])
        self.assertEqual(ids(self.report("expiring")["expired"]), [1])


class ConsumptionTests(ShelfLifeCase):
    def test_partial_use_and_waste_reduce_balance_and_append_history(self):
        self.add("Milk", "--qty", "1.2")
        self.invoke("use", 1, "--qty", ".35", "--date", days_ago(2))
        self.invoke("waste", 1, "--qty", ".10", "--today", TODAY)
        item = self.item()
        self.assertEqual((item["quantity"], item["status"]), ("0.75", "active"))
        self.assertEqual(item["history"], [
            {"date": days_ago(2), "kind": "used", "quantity": "0.35"},
            {"date": str(TODAY), "kind": "wasted", "quantity": "0.1"},
        ])
        self.assertIn("History", self.invoke("show", 1))

    def test_last_event_wins_even_after_majority_waste(self):
        self.add("Milk", "--qty", 10)
        self.invoke("waste", 1, "--qty", 9)
        self.invoke("use", 1)
        item = self.item()
        self.assertEqual((item["status"], item["quantity"], item["history"][-1]["quantity"]), ("used", "0", "1"))

    def test_explicit_remainder_waste_finishes_item(self):
        self.add("Milk", "--qty", ".3")
        self.invoke("use", 1, "--qty", ".2")
        self.invoke("waste", 1, "--qty", ".1")
        self.assertEqual(self.item()["status"], "wasted")
        self.assertEqual(ids(self.report("list", "--status", "wasted")["items"]), [1])

    def test_subtraction_is_exact_beyond_default_decimal_precision(self):
        self.add("Rice", "--qty", "1.000000000000000000000000000001")
        self.invoke("use", 1, "--qty", ".1")
        self.assertEqual(self.item()["quantity"], "0.900000000000000000000000000001")

    def test_overconsumption_rejected_without_writing(self):
        self.add()
        before = self.db.read_bytes()
        for command in ("use", "waste"):
            self.assertIn("exceeds", self.invoke(command, 1, "--qty", "1.01", status=1))
        self.assertEqual(self.db.read_bytes(), before)

    def test_no_reopening_consuming_or_restocking_finished_item(self):
        self.add()
        self.invoke("use", 1)
        before = self.db.read_bytes()
        for args in (("use", 1), ("open", 1), ("waste", 1), ("update", 1, "--qty", 2)):
            self.assertIn("finished", self.invoke(*args, status=1))
        self.assertEqual(self.db.read_bytes(), before)


class ShoppingTests(ShelfLifeCase):
    def test_at_or_below_threshold_per_batch(self):
        self.add("Tea", "--qty", 5, "--low-threshold", 2)
        self.add("Tea", "--low-threshold", 2)
        self.add("Bread", "--low-threshold", 0)
        self.add("Rice")
        self.assertEqual(ids(self.report("shopping")["items"]), [2])
        self.invoke("use", 1, "--qty", 3, "--date", TODAY)
        rows = self.report("shopping")["items"]
        self.assertEqual([(row["id"], row["reason"]) for row in rows], [(1, "low"), (2, "low")])

    def test_out_of_stock_includes_today_and_29_days_ago_not_30_or_future(self):
        batches = (("Tea", "use", 29), ("Rice", "waste", 0), ("Bread", "use", 30), ("Jam", "waste", -1))
        for name, command, age in batches:
            item_id = self.report("add", name)["added"]
            self.invoke(command, item_id, "--date", days_ago(age))
        rows = self.report("shopping")["items"]
        self.assertEqual([(row["name"], row["reason"]) for row in rows], [("Rice", "out"), ("Tea", "out")])

    def test_restock_by_name_ignores_case_unit_and_location(self):
        self.add("Milk", "--location", "fridge")
        self.invoke("use", 1, "--date", TODAY)
        self.add(" MILK ", "--location", "freezer", "--unit", "ml")
        self.assertEqual(self.report("shopping")["items"], [])
        self.invoke("update", 2, "--low-threshold", 1)
        self.assertEqual(ids(self.report("shopping")["items"]), [2])

    def test_only_latest_finish_for_each_name_ties_use_higher_id(self):
        for item_id, age in enumerate((2, 2, 4), 1):
            self.add("Milk")
            self.invoke("waste", item_id, "--date", days_ago(age))
        self.assertEqual(ids(self.report("shopping")["items"]), [2])

    def test_finished_window_uses_final_event_not_added_or_first_use(self):
        self.add("Peas", "--qty", 2, "--added", days_ago(90))
        self.invoke("use", 1, "--date", days_ago(70), "--qty", 1)
        self.assertEqual(self.report("shopping")["items"], [])
        self.invoke("waste", 1, "--date", TODAY)
        self.assertEqual(ids(self.report("shopping")["items"]), [1])


class StatsTests(ShelfLifeCase):
    def test_current_counts_include_all_statuses_by_normalized_location(self):
        self.add("Milk", "--location", "FRIDGE")
        self.add("Juice", "--location", "fridge")
        self.add("Bread")
        self.invoke("use", 1, "--date", TODAY)
        self.invoke("waste", 2, "--date", TODAY)
        result = self.report("stats")
        self.assertEqual(result["as_of"], str(TODAY))
        self.assertEqual(result["by_location"], {"fridge": 2, "pantry": 1})
        self.assertEqual(result["by_status"], {"active": 1, "used": 1, "wasted": 1})

    def test_partial_value_prorated_against_original_not_remaining(self):
        self.add("Yogurt", "--qty", 500, "--unit", "g", "--price", "4.50")
        self.invoke("use", 1, "--qty", 300, "--date", days_ago(3))
        self.invoke("waste", 1, "--qty", 50, "--date", TODAY)
        self.assertEqual(self.report("stats")["periods"]["30d"], {
            "by_unit": {"g": {"used": "300", "wasted": "50", "waste_rate_pct": "14.29"}},
            "used_value": "2.70", "wasted_value": "0.45", "value_waste_rate_pct": "14.29",
        })

    def test_finished_mixed_item_counts_both_kinds_despite_final_status(self):
        self.add("Eggs", "--qty", 6, "--price", 4)
        self.report("waste", 1, "--qty", 2)
        self.report("use", 1)
        totals = self.report("stats")["periods"]["all"]
        self.assertEqual(totals["by_unit"]["pcs"], {"used": "4", "wasted": "2", "waste_rate_pct": "33.33"})
        self.assertEqual((totals["used_value"], totals["wasted_value"]), ("2.67", "1.33"))

    def test_periods_count_event_dates_through_cutoff_only(self):
        self.add("Eggs", "--qty", 6, "--price", 12)
        for age in (90, 89, 30, 29, 0, -1):
            self.invoke("use", 1, "--qty", 1, "--date", days_ago(age))
        periods = self.report("stats")["periods"]
        self.assertEqual(set(periods), {"30d", "90d", "all"})
        for label, count in (("30d", 2), ("90d", 4), ("all", 5)):
            self.assertEqual(periods[label]["by_unit"]["pcs"]["used"], str(count))
            self.assertEqual(periods[label]["used_value"], f"{2 * count}.00")

    def test_quantities_not_combined_across_units_and_unpriced_items_excluded_from_value(self):
        self.add("Flour", "--qty", 400, "--unit", "g")
        self.add("Eggs", "--price", 1)
        self.add("Milk", "--price", 3)
        self.report("waste", 1)
        self.report("waste", 2)
        self.report("use", 3)
        totals = self.report("stats")["periods"]["all"]
        self.assertEqual(totals["by_unit"]["g"], {"used": "0", "wasted": "400", "waste_rate_pct": "100.00"})
        self.assertEqual(totals["by_unit"]["pcs"]["waste_rate_pct"], "50.00")
        self.assertEqual((totals["wasted_value"], totals["value_waste_rate_pct"]), ("1.00", "25.00"))

    def test_sum_before_rounding_half_up(self):
        self.add("Rice", "--qty", 4, "--price", ".01")
        self.report("use", 1, "--qty", 1)
        self.report("use", 1, "--qty", 1)
        self.report("waste", 1)
        totals = self.report("stats")["periods"]["30d"]
        self.assertEqual((totals["used_value"], totals["wasted_value"]), ("0.01", "0.01"))
        self.assertEqual(totals["value_waste_rate_pct"], "50.00")

    def test_correcting_remaining_quantity_recomputes_unit_cost(self):
        self.add("Rice", "--qty", 3, "--price", 8)
        self.report("waste", 1, "--qty", 1)
        self.invoke("update", 1, "--quantity", 3)
        self.assertEqual(self.report("stats")["periods"]["all"]["wasted_value"], "2.00")

    def test_empty_and_zero_price_totals(self):
        result = self.report("stats", "--today", "0001-01-01")
        self.assertEqual(result["by_status"], {"active": 0, "used": 0, "wasted": 0})
        self.assertEqual(result["periods"]["all"]["by_unit"], {})
        self.add("Rice", "--price", 0)
        self.report("waste", 1)
        self.assertEqual(self.report("stats")["periods"]["all"]["value_waste_rate_pct"], "0.00")
        self.assertIn("WASTED_VALUE", self.invoke("stats", "--today", TODAY))


class CsvTests(ShelfLifeCase):
    def test_csv_round_trip_keeps_history_and_special_characters(self):
        self.add('Olives, "green"', "--qty", "1.5", "--unit", "kg", "--category", "Épicerie", "--price", "3.50",
                 "--note", "salt, oil\nlemon", "--expiry", TODAY, "--low-threshold", ".5", "--location", "Fridge")
        self.report("open", 1, "--use-within", 4)
        self.report("use", 1, "--qty", ".9")
        self.report("waste", 1, "--qty", ".2")
        self.add("Juice")
        self.report("waste", 2)
        restored = self.base / "restored.json"
        self.assertEqual(self.invoke("export", self.csv), "exported 2 items\n")
        self.assertEqual(self.invoke("import", self.csv, "--db", restored), "imported 2 items\n")
        self.assertEqual(self.db.read_bytes(), restored.read_bytes())

    def test_minimal_csv_bom_reordered_headers_blank_ids_and_counter(self):
        self.add()
        self.csv.write_text("quantity,id,name,location\n.50,8,Rice, FRIDGE \n2,,Tea,\n", encoding="utf-8-sig")
        self.report("import-csv", self.csv)
        self.assertEqual(self.data()["next_id"], 10)
        self.assertEqual(ids(self.data()["items"]), [1, 8, 9])
        self.assertEqual((self.item(8)["quantity"], self.item(8)["location"]), ("0.5", "fridge"))
        self.assertEqual((self.item(9)["added"], self.item(9)["unit"]), (str(TODAY), "pcs"))

    def test_duplicate_explicit_id_within_batch_rejects_every_row(self):
        self.csv.write_text("id,name,quantity\n7,Rice,1\n7,Milk,2\n", encoding="utf-8")
        self.assertIn("duplicate item id 7", self.invoke("import", self.csv, status=1))
        self.assertFalse(self.db.exists())

    def test_collision_with_existing_id_does_not_append_earlier_rows(self):
        self.add()
        before = self.db.read_bytes()
        self.csv.write_text("id,name,quantity\n,Tea,1\n1,Milk,1\n", encoding="utf-8")
        self.assertIn("CSV line 3", self.invoke("import", self.csv, status=1))
        self.assertEqual(self.db.read_bytes(), before)

    def test_headers_reject_unknown_duplicate_or_missing_fields(self):
        for header in ("", "name", "quantity", "quantity,name,qty", "name,quantity,name"):
            with self.subTest(header=header):
                self.csv.write_text(header + "\n", encoding="utf-8")
                self.assertIn("invalid CSV header", self.invoke("import", self.csv, status=1))
        self.assertFalse(self.db.exists())

    def test_bad_late_row_is_atomic_for_field_errors_and_malformed_csv(self):
        self.add()
        before = self.db.read_bytes()
        for invalid in ("Tea", "Tea,1,,extra", "Tea,1,2026-02-29", "Tea,0,", "Tea,-1,", "Tea,nan,",
                        ",1,", '"Tea,1,'):
            with self.subTest(invalid=invalid):
                self.csv.write_text("name,quantity,expiry\nRice,1,\n" + invalid + "\n", encoding="utf-8")
                self.invoke("import-csv", self.csv, status=1)
                self.assertEqual(self.db.read_bytes(), before)

    def test_rejects_invalid_history_and_inconsistent_status(self):
        valid = '{"date":"2026-12-27","kind":"used","quantity":"1"}'
        for history, status in (("[", "used"), ("{}", "used"), ("[]", "used"), (f"[{valid}]", "wasted"),
                                (f"[{valid.replace('used', 'lost')}]", "used"),
                                ('[{"date":"2026-12-27","kind":"used","quantity":1}]', "used"),
                                ('[{"date":"2026-12-27","kind":"used","kind":"used","quantity":"1"}]', "used")):
            with self.subTest(history=history):
                with self.csv.open("w", newline="", encoding="utf-8") as handle:
                    writer = csv.writer(handle)
                    writer.writerow(["name", "quantity", "history", "status"])
                    writer.writerow(["Tea", 0, history, status])
                self.assertIn("CSV line 2", self.invoke("import", self.csv, status=1))
        self.assertFalse(self.db.exists())

    def test_export_guard_and_force(self):
        self.add()
        self.csv.write_bytes(b"old file")
        self.assertIn("--force", self.invoke("export", self.csv, status=1))
        self.assertEqual(self.csv.read_bytes(), b"old file")
        self.invoke("export-csv", self.csv, "--force")
        self.assertTrue(self.csv.read_bytes().startswith(b"id,name,location,"))

    def test_cannot_export_over_database_or_alias_even_with_force(self):
        self.add()
        before = self.db.read_bytes()
        self.csv.hardlink_to(self.db)
        self.invoke("export", self.db, "--force", status=1)
        self.invoke("export", self.csv, "--force", status=1)
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(self.csv.read_bytes(), before)


class StorageTests(ShelfLifeCase):
    def test_corrupt_database_blocks_add_and_forced_sample(self):
        for broken in (b"", b"\xff", b"{", b"[]", b'{"version":1,"version":1,"next_id":1,"items":[]}',
                       b'{"version":true,"next_id":1,"items":[]}', b'{"version":2,"next_id":1,"items":[]}'):
            with self.subTest(broken=broken):
                self.db.write_bytes(broken)
                for args in (("add", "Milk"), ("sample", "--force")):
                    self.assertIn("invalid database", self.invoke(*args, status=1))
                    self.assertEqual(self.db.read_bytes(), broken)

    def test_rejects_invalid_counters_and_duplicate_ids_on_load(self):
        self.add()
        data = self.data()
        for change in ({"next_id": True}, {"next_id": 1}, {"items": {}}, {"items": data["items"] * 2}, {"extra": 1}):
            with self.subTest(change=change):
                before = json.dumps({**data, **change}).encode()
                self.db.write_bytes(before)
                self.assertIn("invalid database", self.invoke("sample", "--force", status=1))
                self.assertEqual(self.db.read_bytes(), before)

    def test_malformed_item_or_event_never_overwritten(self):
        self.add()
        data = self.data()
        for change in ({"id": True}, {"quantity": 1}, {"price": 2.5}, {"price": "NaN"}, {"note": None},
                       {"name": ""}, {"unit": []}, {"location": None}, {"category": 42}, {"added": "20260201"},
                       {"use_within_days": True}, {"quantity": "0"}, {"status": "used"}, {"history": {}},
                       {"history": [1]}, {"history": [{"date": str(TODAY), "kind": "used", "quantity": "0"}]},
                       {"history": [{"date": str(TODAY), "kind": "used", "quantity": "1", "extra": "bad"}]}):
            with self.subTest(change=change):
                before = json.dumps({**data, "items": [{**data["items"][0], **change}]}).encode()
                self.db.write_bytes(before)
                self.assertIn("invalid database", self.invoke("sample", "--force", status=1))
                self.assertEqual(self.db.read_bytes(), before)

    def test_replace_failure_cleans_same_directory_temp_and_preserves_original(self):
        self.add()
        before = self.db.read_bytes()
        with patch("shelflife.storage.os.replace", side_effect=OSError("replace failed")) as replace:
            self.assertIn("replace failed", self.invoke("use", 1, status=1))
        source, destination = replace.call_args.args
        self.assertEqual(source.parent, self.db.parent)
        self.assertNotEqual(source, destination)
        self.assertEqual(destination, self.db)
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(list(self.base.iterdir()), [self.db])

    def test_fsync_failure_preserves_export(self):
        self.csv.write_bytes(b"old file")
        with patch("shelflife.storage.os.fsync", side_effect=OSError("disk full")):
            self.assertIn("disk full", self.invoke("export", self.csv, "--force", status=1))
        self.assertEqual(self.csv.read_bytes(), b"old file")
        self.assertEqual(list(self.base.iterdir()), [self.csv])

    def test_symlink_database_and_export_targets_refused(self):
        target = self.base / "missing.json"
        self.csv.symlink_to(target)
        self.invoke("export", self.csv, "--force", status=1)
        self.db.symlink_to(target)
        self.invoke("sample", "--force", status=1)
        self.assertTrue(self.db.is_symlink() and self.csv.is_symlink())
        self.assertFalse(target.exists())

    def test_sample_guard_and_deterministic_force(self):
        self.add("My own supplies")
        before = self.db.read_bytes()
        self.assertIn("--force", self.invoke("sample", status=1))
        self.assertEqual(self.db.read_bytes(), before)
        self.invoke("sample", "--force")
        sample = self.db.read_bytes()
        self.assertNotIn(b"My own supplies", sample)
        self.assertEqual(len(self.data()["items"]), 6)
        self.invoke("sample", "--force", "--today", "2025-01-01")
        self.assertEqual(self.db.read_bytes(), sample)

    def test_sample_accepts_valid_empty_database(self):
        self.add()
        self.invoke("delete", 1)
        self.invoke("sample")
        groups = self.report("expiring")
        self.assertEqual([ids(groups[key]) for key in ("expired", "today", "within")], [[1], [2], [3]])

    def test_sample_path_overrides_selected_db(self):
        self.add()
        before = self.db.read_bytes()
        sample = self.base / "sample.json"
        self.invoke("sample", sample)
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(len(self.report("list", "--db", sample)["items"]), 4)
