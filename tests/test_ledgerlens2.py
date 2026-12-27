import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from pathlib import Path

from ledgerlens.budgets import actual, report, set_budget
from ledgerlens.cli import main
from ledgerlens.importers import import_csv, transaction_hash
from ledgerlens.ledger import Ledger
from ledgerlens.models import Account
from ledgerlens.recurring import Recurring, add_recurring, generate, upcoming
from ledgerlens.rules import Rule, add_rule, apply_rule
from ledgerlens.storage import SCHEMA_VERSION, load_ledger, save_ledger


class Phase2Case(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)
        self.db = self.base / "ledger.json"
        ledger = Ledger()
        for name, kind in (
            ("Assets:Checking", "asset"),
            ("Expenses:Food", "expense"),
            ("Expenses:Home", "expense"),
            ("Income:Salary", "income"),
            ("Equity:Opening", "equity"),
        ):
            ledger.add_account(name, kind)
        save_ledger(self.db, ledger)

    def invoke(self, *arguments, status=0):
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            result = main(["--db", str(self.db), *arguments])
        self.assertEqual(result, status, output.getvalue())
        return output.getvalue()

    def payload(self, *arguments, status=0):
        return json.loads(self.invoke(*arguments, "--json", status=status))

    def csv(self, content, name="input.csv"):
        path = self.base / name
        path.write_text(content, encoding="utf-8")
        return path


class ImportTests(Phase2Case):
    def test_import_maps_named_columns(self):
        path = self.csv("when,total,merchant,description\n2024-02-01,-12.50,Market,Food\n")
        data = self.payload("import", str(path), "Assets:Checking", "Expenses:Home",
                            "--date-col", "when", "--amount-col", "total", "--payee-col", "merchant",
                            "--memo-col", "description")
        self.assertEqual(data["imported"], 1)
        self.assertEqual(data["transactions"][0]["postings"][1]["account"], "Expenses:Home")

    def test_import_accepts_date_format(self):
        path = self.csv("date,amount\n02/01/2024,-4\n")
        data = self.payload("import", str(path), "Assets:Checking", "Expenses:Food",
                            "--date-format", "%m/%d/%Y", "--payee-col", "missing")
        self.assertEqual(data["transactions"][0]["date"], "2024-02-01")

    def test_import_inverts_amount_sign(self):
        path = self.csv("date,amount\n2024-02-01,4\n")
        item = self.payload("import", str(path), "Assets:Checking", "Expenses:Food", "--invert")["transactions"][0]
        self.assertEqual(item["postings"][0]["amount"], "-4.00")

    def test_import_deduplicates_on_second_run(self):
        path = self.csv("date,amount,payee,memo\n2024-02-01,-4,Market,Food\n")
        first = self.payload("import", str(path), "Assets:Checking", "Expenses:Food")
        second = self.payload("import", str(path), "Assets:Checking", "Expenses:Food")
        self.assertEqual(first["imported"], 1)
        self.assertEqual((second["imported"], second["skipped"]), (0, 1))

    def test_import_deduplicates_duplicate_rows_in_one_file(self):
        path = self.csv("date,amount,payee,memo\n2024-02-01,-4,Market,Food\n2024-02-01,-4,Market,Food\n")
        data = self.payload("import", str(path), "Assets:Checking", "Expenses:Food")
        self.assertEqual((data["imported"], data["skipped"]), (1, 1))

    def test_import_hash_is_stable(self):
        self.assertEqual(transaction_hash(date(2024, 2, 1), "-4", "Market", "Food"),
                         transaction_hash(date(2024, 2, 1), "-4.00", "Market", "Food"))

    def test_import_dry_run_does_not_write(self):
        path = self.csv("date,amount\n2024-02-01,-4\n")
        before = self.db.read_bytes()
        data = self.payload("import", str(path), "Assets:Checking", "Expenses:Food", "--dry-run")
        self.assertEqual(data["imported"], 1)
        self.assertEqual(before, self.db.read_bytes())

    def test_import_all_or_nothing_rejects_everything_on_error(self):
        path = self.csv("date,amount\n2024-02-01,-4\nbad,not-money\n")
        before = self.db.read_bytes()
        data = self.payload("import", str(path), "Assets:Checking", "Expenses:Food",
                            "--all-or-nothing", status=1)
        self.assertEqual(data["imported"], 1)
        self.assertEqual(before, self.db.read_bytes())

    def test_import_reports_row_errors_and_keeps_valid_rows(self):
        path = self.csv("date,amount\n2024-02-01,-4\nbad,not-money\n")
        data = self.payload("import", str(path), "Assets:Checking", "Expenses:Food", status=1)
        self.assertEqual(data["imported"], 1)
        self.assertEqual(data["errors"][0]["row"], 3)
        self.assertEqual(len(load_ledger(self.db).list_transactions()), 1)

    def test_import_rule_changes_category_and_adds_tags(self):
        self.payload("rule", "add", "Market", "Expenses:Food", "--tag", "groceries")
        path = self.csv("date,amount,payee\n2024-02-01,-4,Market\n")
        item = self.payload("import", str(path), "Assets:Checking", "Expenses:Home")["transactions"][0]
        self.assertEqual(item["postings"][1]["account"], "Expenses:Food")
        self.assertEqual(item["tags"], ["groceries"])

    def test_import_accepts_option_accounts(self):
        path = self.csv("date,amount\n2024-02-01,-4\n")
        data = self.payload("import", str(path), "--target-account", "Assets:Checking",
                            "--category-account", "Expenses:Food")
        self.assertEqual(data["imported"], 1)


class RuleTests(Phase2Case):
    def test_first_matching_rule_wins(self):
        ledger = load_ledger(self.db)
        add_rule(ledger, "Market", "Expenses:Home", ["first"])
        add_rule(ledger, "Market.*", "Expenses:Food", ["second"])
        account, tags = apply_rule(ledger.rules, "Market Store", "Expenses:Home")
        self.assertEqual((account, tags), ("Expenses:Home", ("first",)))

    def test_invalid_regex_is_rejected(self):
        with self.assertRaises(ValueError):
            Rule("[", "Expenses:Food")

    def test_rule_list_and_remove(self):
        item = self.payload("rule", "add", "Market", "Expenses:Food")
        listed = self.payload("rule", "list")
        self.assertEqual(listed["rules"][0]["id"], item["id"])
        removed = self.payload("rule", "remove", item["id"])
        self.assertEqual(removed["id"], item["id"])
        self.assertEqual(self.payload("rule", "list")["rules"], [])

    def test_rules_round_trip_in_storage(self):
        ledger = load_ledger(self.db)
        add_rule(ledger, "Cafe", "Expenses:Food", ["meal"])
        save_ledger(self.db, ledger)
        self.assertEqual(load_ledger(self.db).rules[0].tags, ("meal",))


class BudgetTests(Phase2Case):
    def test_budget_set_and_list(self):
        item = self.payload("budget", "set", "Expenses:Food", "100", "--month", "2024-02")
        self.assertEqual(item["amount"], "100.00")
        listed = self.payload("budget", "list", "--month", "2024-02")
        self.assertEqual(listed["budgets"][0]["account"], "Expenses:Food")

    def test_budget_actual_counts_expense_postings(self):
        self.invoke("add", "--date", "2024-02-03", "--from", "Assets:Checking", "--to", "Expenses:Food",
                    "--amount", "12")
        self.assertEqual(actual(load_ledger(self.db), "Expenses:Food", "2024-02"), 12)

    def test_budget_report_has_remaining_and_percent(self):
        self.payload("budget", "set", "Expenses:Food", "100", "--month", "2024-02")
        self.invoke("add", "--date", "2024-02-03", "--from", "Assets:Checking", "--to", "Expenses:Food",
                    "--amount", "25")
        row = self.payload("budget", "report", "--month", "2024-02")["budgets"][0]
        self.assertEqual((row["remaining"], row["percent"]), ("75.00", "25.00"))

    def test_budget_carryover_math(self):
        ledger = load_ledger(self.db)
        set_budget(ledger, "2024-01", "Expenses:Food", 100, carryover=True)
        set_budget(ledger, "2024-02", "Expenses:Food", 100, carryover=True)
        ledger.transfer("2024-01-10", "Assets:Checking", "Expenses:Food", 30)
        ledger.transfer("2024-02-10", "Assets:Checking", "Expenses:Food", 50)
        rows = report(ledger, "2024-02")
        self.assertEqual((rows[0]["budget"], rows[0]["remaining"]), (170, 120))

    def test_budget_without_carryover_drops_previous_remaining(self):
        ledger = load_ledger(self.db)
        set_budget(ledger, "2024-01", "Expenses:Food", 100, carryover=True)
        set_budget(ledger, "2024-02", "Expenses:Food", 100, carryover=False)
        ledger.transfer("2024-01-10", "Assets:Checking", "Expenses:Food", 30)
        self.assertEqual(report(ledger, "2024-02")[0]["budget"], 100)

    def test_budget_over_budget_flag(self):
        ledger = load_ledger(self.db)
        set_budget(ledger, "2024-02", "Expenses:Food", 10)
        ledger.transfer("2024-02-10", "Assets:Checking", "Expenses:Food", 12)
        self.assertTrue(report(ledger, "2024-02")[0]["over_budget"])

    def test_budget_parent_includes_children(self):
        ledger = load_ledger(self.db)
        ledger.add_account("Expenses:Food:Dining", "expense")
        set_budget(ledger, "2024-02", "Expenses:Food", 100)
        ledger.transfer("2024-02-10", "Assets:Checking", "Expenses:Food:Dining", 12)
        self.assertEqual(report(ledger, "2024-02")[0]["actual"], 12)

    def test_budget_json_has_stable_decimal_strings(self):
        data = self.payload("budget", "set", "Expenses:Food", "10.5", "--month", "2024-02")
        self.assertEqual(data["amount"], "10.50")


class RecurringTests(Phase2Case):
    def test_weekly_dates(self):
        item = Recurring("2024-01-01", "weekly", "Assets:Checking", "Expenses:Food", 5, count=3)
        self.assertEqual(item.dates_until("2024-02-01"), [date(2024, 1, 1), date(2024, 1, 8), date(2024, 1, 15)])

    def test_monthly_end_anchor(self):
        item = Recurring("2024-01-31", "monthly", "Assets:Checking", "Expenses:Food", 5, count=4)
        self.assertEqual(item.dates_until("2024-05-01"), [date(2024, 1, 31), date(2024, 2, 29),
                                                          date(2024, 3, 31), date(2024, 4, 30)])

    def test_yearly_leap_anchor(self):
        item = Recurring("2024-02-29", "yearly", "Assets:Checking", "Expenses:Food", 5, count=3)
        self.assertEqual(item.dates_until("2026-12-31"), [date(2024, 2, 29), date(2025, 2, 28), date(2026, 2, 28)])

    def test_end_date_limits_occurrences(self):
        item = Recurring("2024-01-01", "weekly", "Assets:Checking", "Expenses:Food", 5,
                         end_date="2024-01-10")
        self.assertEqual(len(item.dates_until("2024-02-01")), 2)

    def test_count_limits_occurrences(self):
        item = Recurring("2024-01-01", "weekly", "Assets:Checking", "Expenses:Food", 5, count=2)
        self.assertEqual(len(item.dates_until("2024-02-01")), 2)

    def test_upcoming_lists_un_generated_occurrences(self):
        ledger = load_ledger(self.db)
        add_recurring(ledger, start_date="2024-01-01", schedule="weekly", source="Assets:Checking",
                      destination="Expenses:Food", amount=5, count=2)
        self.assertEqual(len(upcoming(ledger, "2024-01-20")), 2)

    def test_generate_tags_transactions_recurring(self):
        ledger = load_ledger(self.db)
        add_recurring(ledger, start_date="2024-02-01", schedule="monthly", source="Assets:Checking",
                      destination="Expenses:Food", amount=5, count=1)
        created = generate(ledger, "2024-02-28")
        self.assertIn("recurring", created[0].tags)

    def test_generate_is_idempotent(self):
        ledger = load_ledger(self.db)
        add_recurring(ledger, start_date="2024-02-01", schedule="monthly", source="Assets:Checking",
                      destination="Expenses:Food", amount=5, count=2)
        self.assertEqual(len(generate(ledger, "2024-04-01")), 2)
        self.assertEqual(len(generate(ledger, "2024-04-01")), 0)

    def test_recurring_cli_list_and_remove(self):
        item = self.payload("recurring", "add", "--start", "2024-02-01", "--schedule", "weekly",
                            "--from", "Assets:Checking", "--to", "Expenses:Food", "--amount", "5")
        self.assertEqual(len(self.payload("recurring", "list")["recurring"]), 1)
        self.payload("recurring", "remove", item["id"])
        self.assertEqual(self.payload("recurring", "list")["recurring"], [])

    def test_recurring_storage_round_trip(self):
        ledger = load_ledger(self.db)
        add_recurring(ledger, start_date="2024-02-01", schedule="yearly", source="Assets:Checking",
                      destination="Expenses:Food", amount=5)
        save_ledger(self.db, ledger)
        self.assertEqual(load_ledger(self.db).recurring[0].schedule, "yearly")


class MigrationTests(Phase2Case):
    def test_phase_one_file_loads_with_empty_phase_two_state(self):
        data = {"schema_version": 1, "accounts": [Account("Assets:Checking", "asset").to_dict()],
                "transactions": []}
        self.db.write_text(json.dumps(data), encoding="utf-8")
        ledger = load_ledger(self.db)
        self.assertEqual((ledger.rules, ledger.budgets, ledger.recurring, ledger.import_hashes), ([], [], [], set()))

    def test_saving_migrated_file_bumps_schema(self):
        data = {"schema_version": 1, "accounts": [], "transactions": []}
        self.db.write_text(json.dumps(data), encoding="utf-8")
        save_ledger(self.db, load_ledger(self.db))
        self.assertEqual(json.loads(self.db.read_text())["schema_version"], SCHEMA_VERSION)

    def test_import_hashes_round_trip(self):
        ledger = load_ledger(self.db)
        ledger.import_hashes.add("abc")
        save_ledger(self.db, ledger)
        self.assertEqual(load_ledger(self.db).import_hashes, {"abc"})

    def test_empty_phase_two_collections_round_trip(self):
        ledger = load_ledger(self.db)
        save_ledger(self.db, ledger)
        restored = load_ledger(self.db)
        self.assertEqual((restored.rules, restored.budgets, restored.recurring), ([], [], []))

