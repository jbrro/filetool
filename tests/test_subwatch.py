import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from pathlib import Path

from subwatch.cli import main
from subwatch.data import (
    add_subscription,
    advance_date,
    due_items,
    ics_text,
    list_items,
    load_database,
    parse_amount,
    report_data,
    write_database,
)


class SubwatchCase(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(sandbox.cleanup)
        self.base = Path(sandbox.name)
        self.db = self.base / "subwatch.json"

    def invoke(self, *arguments, status=0):
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            try:
                result = main(["--db", str(self.db), *arguments])
            except SystemExit as error:
                result = error.code
        self.assertEqual(result, status, output.getvalue())
        return output.getvalue()

    def add(self, name, price="10", cycle="monthly", next_date="2027-01-15", **options):
        arguments = [
            "add", name, "--price", price, "--cycle", cycle, "--next", next_date,
        ]
        for key, value in options.items():
            flag = "--" + key.replace("_", "-")
            if value is not None:
                arguments.extend([flag, str(value)])
        self.invoke(*arguments)

    def data(self):
        return load_database(self.db)


class SubwatchCoreTests(SubwatchCase):
    def test_add_and_list_json(self):
        self.add("Video", "12.50", trial_end="2027-01-10", remind_days=4)
        output = self.invoke("list", "--json", "--as-of", "2027-01-01")
        payload = json.loads(output)
        item = payload["subscriptions"][0]
        self.assertEqual(item["name"], "Video")
        self.assertEqual(item["price"], "12.50")
        self.assertEqual(item["days_left"], 14)
        self.assertTrue(item["trial"])

    def test_decimal_money_accepts_zero_and_rejects_bad_values(self):
        self.assertEqual(parse_amount("0"), 0)
        self.assertEqual(parse_amount("12.005"), parse_amount("12.005"))
        for value in ("-0.01", "NaN", "Infinity", "-Infinity", "not-money"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    parse_amount(value)

    def test_add_rejects_invalid_cli_amount_and_date(self):
        self.invoke("add", "Bad", "--price", "-1", "--cycle", "monthly", "--next", "2027-01-01", status=2)
        self.invoke("add", "Bad", "--price", "1", "--cycle", "monthly", "--next", "2027-2-1", status=2)
        self.assertFalse(self.db.exists())

    def test_add_rejects_case_insensitive_active_duplicate(self):
        self.add("Streaming")
        output = self.invoke(
            "add", "streaming", "--price", "1", "--cycle", "monthly", "--next", "2027-02-15", status=1
        )
        self.assertIn("duplicate active", output)
        self.assertEqual(len(self.data()["subscriptions"]), 1)

    def test_cancelled_duplicate_name_can_be_readded(self):
        self.add("Gym")
        self.invoke("cancel", "gym", "--as-of", "2027-01-02")
        self.add("GYM", next_date="2027-02-01")
        records = self.data()["subscriptions"]
        self.assertEqual(len(records), 2)
        self.assertEqual(sum(record["cancelled_date"] is None for record in records), 1)

    def test_invalid_currency_and_cycle(self):
        self.invoke(
            "add", "Bad", "--price", "1", "--cycle", "monthly", "--next", "2027-01-01",
            "--currency", "US", status=1,
        )
        self.invoke(
            "add", "Bad", "--price", "1", "--cycle", "daily", "--next", "2027-01-01", status=2,
        )

    def test_corrupt_database_errors_without_overwriting(self):
        self.db.write_text("{not json", encoding="utf-8")
        original = self.db.read_bytes()
        output = self.invoke("list", status=1)
        self.assertIn("not valid JSON", output)
        self.assertEqual(self.db.read_bytes(), original)

    def test_invalid_database_schema_errors_without_overwriting(self):
        self.db.write_text(json.dumps({"version": 1, "subscriptions": [{"name": "missing"}]}), encoding="utf-8")
        original = self.db.read_bytes()
        output = self.invoke("add", "New", "--price", "1", "--cycle", "monthly", "--next", "2027-01-01", status=1)
        self.assertIn("missing", output)
        self.assertEqual(self.db.read_bytes(), original)

    def test_missing_database_is_created_by_write(self):
        self.assertEqual(load_database(self.db)["subscriptions"], [])
        self.add("New")
        self.assertTrue(self.db.exists())
        self.assertEqual(len(self.data()["subscriptions"]), 1)

    def test_advance_month_end_returns_to_anchor(self):
        self.assertEqual(advance_date("2027-01-31", "monthly", 31), date(2027, 2, 28))
        self.assertEqual(advance_date("2027-02-28", "monthly", 31), date(2027, 3, 31))
        self.assertEqual(advance_date("2028-01-31", "monthly", 31), date(2028, 2, 29))
        self.assertEqual(advance_date("2028-02-29", "monthly", 31), date(2028, 3, 31))

    def test_advance_quarterly_yearly_and_weekly(self):
        self.assertEqual(advance_date("2027-01-31", "quarterly", 31), date(2027, 4, 30))
        self.assertEqual(advance_date("2027-04-30", "quarterly", 31), date(2027, 7, 31))
        self.assertEqual(advance_date("2027-02-28", "yearly", 29), date(2028, 2, 29))
        self.assertEqual(advance_date("2027-01-01", "weekly"), date(2027, 1, 8))

    def test_advance_cli_updates_stored_date(self):
        self.add("Hosting", next_date="2027-01-31")
        output = self.invoke("advance", "hosting")
        self.assertIn("2027-02-28", output)
        self.assertEqual(self.data()["subscriptions"][0]["next"], "2027-02-28")

    def test_list_hides_cancelled_and_all_shows_it_sorted(self):
        self.add("Later", next_date="2027-03-01")
        self.add("Soon", next_date="2027-01-01")
        self.invoke("cancel", "soon", "--as-of", "2026-12-20")
        output = self.invoke("list", "--json", "--as-of", "2026-12-20")
        self.assertEqual([item["name"] for item in json.loads(output)["subscriptions"]], ["Later"])
        output = self.invoke("list", "--all", "--json", "--as-of", "2026-12-20")
        self.assertEqual([item["name"] for item in json.loads(output)["subscriptions"]], ["Soon", "Later"])

    def test_due_includes_boundary_and_trial_events(self):
        self.add("Boundary", next_date="2027-01-08")
        self.add("Outside", next_date="2027-01-09")
        self.add("Trial", next_date="2027-02-01", trial_end="2027-01-05")
        output = self.invoke("due", "--json", "--as-of", "2027-01-01", "--within", "7")
        payload = json.loads(output)
        self.assertEqual([item["name"] for item in payload["subscriptions"]], ["Trial", "Boundary"])
        trial = payload["subscriptions"][0]
        self.assertEqual({event["kind"] for event in trial["events"]}, {"trial_end"})
        self.assertEqual(trial["events"][0]["status"], "TRIAL ENDS")

    def test_due_today_returns_one_and_marks_today(self):
        self.add("Today", next_date="2027-01-01")
        output = self.invoke("due", "--as-of", "2027-01-01", "--within", "0", status=1)
        self.assertIn("DUE TODAY RENEWS", output)

    def test_due_overdue_returns_one_and_cancelled_never_appears(self):
        self.add("Old", next_date="2026-12-31")
        self.add("Cancelled", next_date="2026-12-31")
        self.invoke("cancel", "cancelled", "--as-of", "2026-12-20")
        output = self.invoke("due", "--as-of", "2027-01-01", "--within", "0", status=1)
        self.assertIn("OVERDUE RENEWS", output)
        self.assertNotIn("Cancelled", output)

    def test_due_future_window_has_zero_exit(self):
        self.add("Future", next_date="2027-01-10")
        output = self.invoke("due", "--as-of", "2027-01-01", "--within", "9")
        self.assertIn("RENEWS", output)

    def test_cancel_and_remove_are_exact_case_insensitive(self):
        self.add("Cloud Storage")
        self.invoke("cancel", "cloud storage", "--as-of", "2027-01-03")
        self.assertEqual(self.data()["subscriptions"][0]["cancelled_date"], "2027-01-03")
        self.invoke("remove", "CLOUD STORAGE")
        self.assertEqual(self.data()["subscriptions"], [])
        output = self.invoke("remove", "cloud", status=1)
        self.assertIn("unknown subscription", output)


class SubwatchReportAndExportTests(SubwatchCase):
    def test_report_totals_counts_and_next_upcoming(self):
        self.add("Weekly", "10", "weekly", "2027-01-10")
        self.add("Monthly", "12.50", "monthly", "2027-01-20", trial_end="2027-01-05")
        self.add("Euro", "30", "quarterly", "2027-02-01", currency="EUR")
        self.add("Overdue", "99", "monthly", "2026-12-01")
        self.add("Cancelled", "100", "monthly", "2027-01-02")
        self.invoke("cancel", "cancelled", "--as-of", "2026-12-20")
        result = report_data(self.data(), "2027-01-01")
        self.assertEqual(result["counts"], {"active": 4, "cancelled": 1, "trials": 1})
        self.assertEqual(result["totals"]["USD"], {"monthly": "154.83", "yearly": "1858.00"})
        self.assertEqual(result["totals"]["EUR"], {"monthly": "10.00", "yearly": "120.00"})
        self.assertEqual(result["next_charge"]["name"], "Weekly")

    def test_report_json_and_cancelled_cost_exclusion(self):
        self.add("Only", "1", next_date="2027-01-02")
        self.invoke("cancel", "only", "--as-of", "2027-01-01")
        output = self.invoke("report", "--json", "--as-of", "2027-01-01")
        result = json.loads(output)
        self.assertEqual(result["counts"]["active"], 0)
        self.assertEqual(result["totals"], {})
        self.assertIsNone(result["next_charge"])

    def test_ics_has_crlf_events_escaping_and_stable_uids(self):
        self.add(
            "A,B;C\nD", "9.99", next_date="2027-01-10", trial_end="2027-01-05",
            note="note,semi;slash\\line\nnext", cancel_url="https://example.test/a;b,c", remind_days=2,
        )
        database = self.data()
        first = ics_text(database, 5)
        second = ics_text(database, 5)
        self.assertIn("\r\n", first)
        self.assertEqual(first.count("BEGIN:VEVENT"), 2)
        self.assertIn("SUMMARY:Subscription renewal: A\\,B\\;C\\nD", first)
        self.assertIn("DESCRIPTION:note\\,semi\\;slash\\\\line\\nnext", first)
        self.assertIn("TRIGGER:-P2D", first)
        self.assertIn("UID:" + database["subscriptions"][0]["id"] + "@subwatch", first)
        self.assertIn("UID:" + database["subscriptions"][0]["id"] + "-trial@subwatch", first)
        first_uids = [line for line in first.splitlines() if line.startswith("UID:")]
        second_uids = [line for line in second.splitlines() if line.startswith("UID:")]
        self.assertEqual(first_uids, second_uids)

    def test_ics_cli_refuses_overwrite_unless_forced(self):
        self.add("Calendar")
        path = self.base / "calendar.ics"
        self.invoke("export-ics", str(path), "--remind-days", "4")
        original = path.read_bytes()
        output = self.invoke("export-ics", str(path), status=1)
        self.assertIn("refusing to overwrite", output)
        self.assertEqual(path.read_bytes(), original)
        self.invoke("export-ics", str(path), "--force")

    def test_ics_excludes_cancelled(self):
        self.add("Keep")
        self.add("Drop", next_date="2027-01-16")
        self.invoke("cancel", "drop", "--as-of", "2027-01-01")
        contents = ics_text(self.data())
        self.assertIn("Keep", contents)
        self.assertNotIn("Drop", contents)


class SubwatchCsvTests(SubwatchCase):
    def test_csv_round_trip_preserves_records(self):
        self.add("One", "1.25", "monthly", "2027-01-01", note="hello, world", remind_days=2)
        self.add("Two", "3", "yearly", "2027-02-01", trial_end="2027-01-15")
        self.invoke("cancel", "two", "--as-of", "2026-12-20")
        csv_path = self.base / "export.csv"
        self.invoke("export-csv", str(csv_path))
        target_db = self.base / "target.json"
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            self.assertEqual(main(["--db", str(target_db), "import-csv", str(csv_path)]), 0, output.getvalue())
        self.assertEqual(load_database(target_db)["subscriptions"], self.data()["subscriptions"])

    def test_csv_import_invalid_rows_is_all_or_nothing(self):
        self.add("Existing")
        before = self.db.read_bytes()
        path = self.base / "bad.csv"
        path.write_text(
            "name,price,currency,cycle,next\nGood,2,USD,monthly,2027-01-01\nBad,NaN,USD,monthly,2027-01-01\n",
            encoding="utf-8",
        )
        output = self.invoke("import-csv", str(path), status=1)
        self.assertIn("CSV import failed", output)
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(len(self.data()["subscriptions"]), 1)

    def test_csv_import_duplicate_active_name_is_rejected(self):
        self.add("Existing")
        path = self.base / "duplicate.csv"
        path.write_text("name,price,currency,cycle,next\nexisting,2,USD,monthly,2027-01-01\n", encoding="utf-8")
        output = self.invoke("import-csv", str(path), status=1)
        self.assertIn("duplicate active subscription name", output)
        self.assertEqual(len(self.data()["subscriptions"]), 1)

    def test_csv_export_refuses_overwrite(self):
        self.add("One")
        path = self.base / "out.csv"
        self.invoke("export-csv", str(path))
        output = self.invoke("export-csv", str(path), status=1)
        self.assertIn("refusing to overwrite", output)


class SubwatchCliTests(SubwatchCase):
    def test_cli_sequence_add_list_due_cancel_advance_remove(self):
        self.add("Sequence", next_date="2027-01-01")
        self.assertIn("Sequence", self.invoke("list", "--as-of", "2026-12-26"))
        self.assertIn("RENEWS", self.invoke("due", "--as-of", "2026-12-26", "--within", "7"))
        self.invoke("advance", "sequence")
        self.assertIn("2027-02-01", self.invoke("list"))
        self.invoke("cancel", "SEQUENCE", "--as-of", "2027-01-01")
        self.assertIn("CANCELLED", self.invoke("list", "--all"))
        self.invoke("remove", "sequence")
        self.assertIn("No matching subscriptions.", self.invoke("list"))

    def test_global_options_work_before_and_after_subcommand(self):
        self.invoke("add", "Option", "--price", "1", "--cycle", "monthly", "--next", "2027-01-01")
        output = self.invoke("list", "--as-of", "2026-12-26", "--json")
        self.assertEqual(json.loads(output)["subscriptions"][0]["name"], "Option")
        other_db = self.base / "other.json"
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            self.assertEqual(main(["list", "--db", str(other_db)]), 0)
        self.assertIn("No matching subscriptions.", output.getvalue())

    def test_unknown_advance_and_cancel_errors(self):
        self.assertIn("unknown active subscription", self.invoke("advance", "Nope", status=1))
        self.assertIn("unknown active subscription", self.invoke("cancel", "Nope", status=1))


if __name__ == "__main__":
    unittest.main()
