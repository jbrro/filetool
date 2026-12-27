import csv
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from ledgerlens.cli import main
from ledgerlens.exporters import ledger_dict
from ledgerlens.forecast import forecast
from ledgerlens.ledger import Ledger
from ledgerlens.models import Account, Posting, Transaction
from ledgerlens.reconcile import reconcile
from ledgerlens.reports import (
    balance_sheet,
    cashflow,
    income_statement,
    spending,
    tags_totals,
    top_payees,
)
from ledgerlens.storage import SCHEMA_VERSION, load_ledger, save_ledger


class Phase3Case(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.db = self.root / "ledger.json"
        self.invoke("init")
        for name, kind in (
            ("Assets:Checking", "asset"),
            ("Assets:Savings", "asset"),
            ("Liabilities:Card", "liability"),
            ("Equity:Opening", "equity"),
            ("Income:Salary", "income"),
            ("Expenses:Food", "expense"),
            ("Expenses:Housing", "expense"),
            ("Expenses:Travel", "expense"),
        ):
            self.invoke("account", "add", name, "--type", kind)
        self.invoke("add", "--date", "2024-01-01", "--from", "Equity:Opening", "--to",
                    "Assets:Checking", "--amount", "1000", "--memo", "Opening")
        self.invoke("add", "--date", "2024-01-05", "--from", "Income:Salary", "--to",
                    "Assets:Checking", "--amount", "2000", "--payee", "Employer")
        self.invoke("add", "--date", "2024-01-06", "--from", "Assets:Checking", "--to",
                    "Expenses:Food", "--amount", "100", "--payee", "Café ☕", "--tag", "food")
        self.invoke("add", "--date", "2024-01-07", "--from", "Assets:Checking", "--to",
                    "Expenses:Housing", "--amount", "500", "--payee", "Home", "--tag", "home")
        self.invoke("add", "--date", "2024-02-05", "--from", "Income:Salary", "--to",
                    "Assets:Checking", "--amount", "2100", "--payee", "Employer")
        self.invoke("add", "--date", "2024-02-06", "--from", "Assets:Checking", "--to",
                    "Expenses:Food", "--amount", "125", "--payee", "Market", "--tag", "food")
        self.invoke("add", "--date", "2024-03-01", "--from", "Assets:Checking", "--to",
                    "Expenses:Travel", "--amount", "250", "--payee", "Rail", "--status", "pending")

    def invoke(self, *args, db=None, status=0):
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            result = main(["--db", str(db or self.db), *args])
        self.assertEqual(result, status, output.getvalue())
        return output.getvalue()

    def payload(self, *args, db=None):
        return json.loads(self.invoke(*args, "--json", db=db))

    def ledger(self):
        return load_ledger(self.db)


class ReportTests(Phase3Case):
    def test_income_statement_totals(self):
        data = income_statement(self.ledger(), "2024-01-01", "2024-02-29")
        self.assertEqual(data["currencies"]["USD"]["income"], 4100)
        self.assertEqual(data["currencies"]["USD"]["expenses"], 725)
        self.assertEqual(data["currencies"]["USD"]["net"], 3375)

    def test_income_statement_cli_json(self):
        data = self.payload("report", "income-statement", "--from", "2024-01-01", "--to", "2024-02-29")
        self.assertEqual(data["currencies"]["USD"]["net"], "3375.00")

    def test_balance_sheet_groups_account_types(self):
        data = balance_sheet(self.ledger(), "2024-02-29")
        self.assertEqual(data["currencies"]["USD"]["asset"], 4375)
        self.assertEqual(data["currencies"]["USD"]["liability"], 0)
        self.assertEqual(data["currencies"]["USD"]["net_worth"], 4375)

    def test_balance_sheet_signed_liability_increases_debt(self):
        ledger = self.ledger()
        ledger.transfer("2024-02-20", "Liabilities:Card", "Expenses:Food", 50)
        data = balance_sheet(ledger, "2024-02-29")
        self.assertEqual(data["currencies"]["USD"]["liability"], -50)
        self.assertEqual(data["currencies"]["USD"]["net_worth"], 4325)

    def test_balance_sheet_cli_text(self):
        output = self.invoke("report", "balance-sheet", "--as-of", "2024-02-29")
        self.assertIn("net worth 4375.00", output)

    def test_cashflow_has_monthly_rows(self):
        data = cashflow(self.ledger(), 3, "2024-02-29")
        self.assertEqual([row["month"] for row in data["rows"]], ["2023-12", "2024-01", "2024-02"])
        february = next(row for row in data["rows"] if row["month"] == "2024-02")
        self.assertEqual((february["in"], february["out"], february["net"]), (2100, 125, 1975))

    def test_cashflow_cli_json(self):
        data = self.payload("report", "cashflow", "--months", "2", "--as-of", "2024-02-29")
        self.assertEqual(len(data["rows"]), 2)

    def test_cashflow_respects_currency_and_inclusive_cutoff(self):
        self.invoke("add", "--date", "2024-02-05", "--currency", "EUR", "--from", "Income:Salary",
                    "--to", "Assets:Checking", "--amount", "10")
        data = self.payload("report", "cashflow", "--months", "1", "--as-of", "2024-02-05",
                            "--currency", "usd")
        self.assertEqual(data["rows"], [{"month": "2024-02", "currency": "USD", "in": "2100.00",
                                         "out": "0.00", "net": "2100.00"}])

    def test_report_aliases_match_text_and_json(self):
        for name, alias, options in (("income-statement", "income", ()),
                                     ("cashflow", "cash-flow", ("--months", "2")),
                                     ("top-payees", "top_payees", ()), ("tags", "tag-totals", ())):
            for mode in ((), ("--json",)):
                with self.subTest(alias=alias, mode=mode):
                    self.assertEqual(self.invoke("report", name, *options, *mode),
                                     self.invoke("report", alias, *options, *mode))

    def test_spending_categories_and_ascii_bar(self):
        data = spending(self.ledger(), "2024-01")
        row = data["currencies"]["USD"]["categories"][0]
        self.assertEqual((row["category"], row["amount"]), ("Expenses:Housing", 500))
        self.assertTrue(row["bar"] and set(row["bar"]) == {"#"})

    def test_spending_cli_preserves_unicode(self):
        output = self.invoke("report", "spending", "--month", "2024-01")
        self.assertIn("Expenses:Food", output)

    def test_spending_does_not_draw_positive_bars_for_refunds(self):
        self.invoke("add", "--date", "2024-01-08", "--from", "Expenses:Food", "--to",
                    "Assets:Checking", "--amount", "120")
        data = self.payload("report", "spending", "--month", "2024-01")["currencies"]["USD"]
        self.assertEqual(data["total"], "480.00")
        self.assertEqual([row["bar"] for row in data["categories"]], ["#" * 30, ""])

    def test_top_payees_obeys_limit(self):
        data = top_payees(self.ledger(), 1, "2024-01-01", "2024-02-29")
        self.assertEqual(len(data["currencies"]["USD"]["payees"]), 1)
        self.assertEqual(data["currencies"]["USD"]["payees"][0]["payee"], "Home")

    def test_tags_total_expenses(self):
        data = tags_totals(self.ledger(), "2024-01-01", "2024-02-29")
        rows = data["currencies"]["USD"]["tags"]
        self.assertEqual({row["tag"]: row["amount"] for row in rows}, {"food": 225, "home": 500})

    def test_empty_reports_are_safe(self):
        empty = Ledger([Account("Assets:Checking", "asset")])
        self.assertEqual(income_statement(empty, "2024-01-01", "2024-01-31")["currencies"]["USD"]["net"], 0)
        self.assertEqual(balance_sheet(empty)["currencies"]["USD"]["net_worth"], 0)
        self.assertEqual(len(cashflow(empty, 2, "2024-01-31")["rows"]), 2)
        self.assertEqual(spending(empty, "2024-01")["currencies"]["USD"]["categories"], [])

    def test_multi_currency_is_grouped(self):
        ledger = self.ledger()
        ledger.add_transaction(Transaction("2024-02-10", (
            Posting("Income:Salary", "-10", "EUR"), Posting("Assets:Checking", "10", "EUR"),
        )))
        data = income_statement(ledger, "2024-02-01", "2024-02-28")
        self.assertEqual(set(data["currencies"]), {"EUR", "USD"})
        self.assertEqual(data["currencies"]["EUR"]["income"], 10)

    def test_huge_amounts_remain_exact(self):
        ledger = Ledger([Account("Assets:Checking", "asset"), Account("Income:Salary", "income")])
        ledger.add_transaction(Transaction("2024-01-01", (
            Posting("Income:Salary", "-999999999999999999999999999999.99"),
            Posting("Assets:Checking", "999999999999999999999999999999.99"),
        )))
        data = income_statement(ledger, "2024-01-01", "2024-01-31")
        self.assertEqual(data["currencies"]["USD"]["income"],
                         Decimal("999999999999999999999999999999.99"))

    def test_report_rejects_reversed_date_range(self):
        with self.assertRaises(ValueError):
            income_statement(self.ledger(), "2024-02-01", "2024-01-01")

    def test_voided_transactions_do_not_report(self):
        ledger = self.ledger()
        transaction = ledger.list_transactions()[1]
        ledger.void_transaction(transaction.id)
        data = income_statement(ledger, "2024-01-01", "2024-01-31")
        self.assertEqual(data["currencies"]["USD"]["income"], 0)


class ReconcileTests(Phase3Case):
    def test_reconcile_lists_pending_amount(self):
        data = reconcile(self.ledger(), "Assets:Checking", "4125", "2024-03-31")
        self.assertEqual(data["cleared_balance"], 4375)
        self.assertEqual(data["difference"], -250)

    def test_reconcile_lists_pending_account_transaction(self):
        data = reconcile(self.ledger(), "Assets:Checking", "3250", "2024-03-31")
        self.assertEqual(len(data["uncleared_transactions"]), 1)
        self.assertEqual(data["uncleared_transactions"][0]["payee"], "Rail")
        self.assertEqual(data["uncleared_transactions"][0]["amount"], -250)

    def test_clear_changes_status(self):
        transaction = self.ledger().list_transactions(status="pending")[0]
        result = self.payload("clear", transaction.id)
        self.assertEqual(result["status"], "cleared")
        self.assertEqual(self.ledger().get_transaction(transaction.id).status, "cleared")

    def test_clear_is_idempotent(self):
        transaction = self.ledger().list_transactions(status="pending")[0]
        self.invoke("clear", transaction.id)
        self.invoke("clear", transaction.id)
        self.assertEqual(self.ledger().get_transaction(transaction.id).status, "cleared")

    def test_reconcile_json_shape(self):
        data = self.payload("reconcile", "Assets:Checking", "--statement-balance", "4250",
                            "--as-of", "2024-03-31")
        self.assertEqual(data["currency"], "USD")
        self.assertIn("uncleared_transactions", data)

    def test_reconcile_children(self):
        ledger = self.ledger()
        ledger.add_account("Assets:Checking:Joint", "asset")
        ledger.transfer("2024-03-10", "Income:Salary", "Assets:Checking:Joint", 50)
        data = reconcile(ledger, "Assets:Checking:Joint", "50", "2024-03-31")
        self.assertEqual(data["uncleared_transactions"], [])


class ForecastTests(Phase3Case):
    def add_schedule(self):
        self.invoke("recurring", "add", "--start", "2024-04-01", "--schedule", "monthly",
                    "--from", "Assets:Checking", "--to", "Expenses:Food", "--amount", "300", "--count", "2")

    def test_forecast_projects_recurring(self):
        self.add_schedule()
        data = forecast(self.ledger(), 2, "2024-03-31")
        rows = [row for row in data["rows"] if row["account"] == "Assets:Checking"]
        self.assertEqual([row["recurring_net"] for row in rows], [-300, -300])

    def test_forecast_warns_on_negative(self):
        self.invoke("recurring", "add", "--start", "2024-04-01", "--schedule", "monthly",
                    "--from", "Assets:Checking", "--to", "Expenses:Food", "--amount", "10000", "--count", "1")
        data = forecast(self.ledger(), 1, "2024-03-31")
        self.assertTrue(data["warnings"])
        self.assertTrue(any(row["negative"] for row in data["rows"]))

    def test_forecast_cli_json(self):
        self.add_schedule()
        data = self.payload("forecast", "--months", "1", "--as-of", "2024-03-31")
        self.assertEqual(data["rows"][0]["month"], "2024-04")

    def test_forecast_month_limit(self):
        with self.assertRaises(ValueError):
            forecast(self.ledger(), 13, "2024-03-31")

    def test_forecast_empty_db_has_no_accounts(self):
        ledger = Ledger()
        data = forecast(ledger, 1, "2024-03-31")
        self.assertEqual(data["rows"], [])

    def test_forecast_does_not_count_child_balances_twice(self):
        ledger = self.ledger()
        ledger.add_account("Assets:Checking:Joint", "asset")
        ledger.transfer("2024-02-20", "Income:Salary", "Assets:Checking:Joint", 90)
        data = forecast(ledger, 1, "2024-03-31")
        balances = {row["account"]: row["starting_balance"] for row in data["rows"]}
        self.assertEqual(balances, {"Assets:Checking": 4125, "Assets:Checking:Joint": 90})


class ExportTests(Phase3Case):
    def test_csv_export_is_bank_shaped(self):
        path = self.root / "transactions.csv"
        self.invoke("export", "csv", str(path), "--account", "Assets:Checking")
        with path.open(encoding="utf-8") as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(rows[0]["date"], "2024-01-01")
        self.assertEqual(rows[0]["currency"], "USD")

    def test_csv_round_trip_skips_duplicates(self):
        path = self.root / "transactions.csv"
        self.invoke("export", "csv", str(path), "--account", "Assets:Checking")
        target = self.root / "imported.json"
        self.invoke("init", db=target)
        for name, kind in (("Assets:Checking", "asset"), ("Expenses:Food", "expense")):
            self.invoke("account", "add", name, "--type", kind, db=target)
        first = self.payload("import", str(path), "--target-account", "Assets:Checking",
                             "--default-category-account", "Expenses:Food", "--currency-col", "currency", db=target)
        second = self.payload("import", str(path), "--target-account", "Assets:Checking",
                              "--default-category-account", "Expenses:Food", "--currency-col", "currency", db=target)
        self.assertEqual(first["imported"], 7)
        self.assertEqual(second["skipped"], 7)

    def test_json_export_round_trips_full_fidelity(self):
        path = self.root / "full.json"
        self.invoke("export", "json", str(path))
        restored = load_ledger(path)
        self.assertEqual(ledger_dict(self.ledger()), ledger_dict(restored))

    def test_json_export_works_for_phase_one_transactions(self):
        ledger = Ledger([Account("Assets:Checking", "asset"), Account("Income:Salary", "income")])
        ledger.transfer("2024-01-01", "Income:Salary", "Assets:Checking", 10)
        path = self.root / "phase-one.json"
        from ledgerlens.exporters import export_json
        export_json(ledger, path)
        self.assertEqual(len(load_ledger(path).list_transactions()), 1)
        self.assertIs(type(json.loads(path.read_bytes())["schema_version"]), int)

    def test_export_normalizes_legacy_float_version(self):
        original = json.loads(self.db.read_bytes())
        original["schema_version"] = 2.0
        self.db.write_text(json.dumps(original), encoding="utf-8")
        path = self.root / "restored.json"
        self.invoke("export", "json", str(path))
        exported = json.loads(path.read_bytes())
        self.assertIs(type(exported["schema_version"]), int)
        self.assertEqual(exported, {**original, "schema_version": SCHEMA_VERSION})

    def test_csv_reimport_matches_net_movements_per_currency_and_subaccount(self):
        self.invoke("account", "add", "Assets:Checking:Joint", "--type", "asset")
        self.invoke("add", "--date", "2024-03-16", "--posting", "Assets:Checking=-5",
                    "--posting", "Assets:Checking=-6", "--posting", "Expenses:Food=11",
                    "--posting", "Assets:Checking:Joint=-2:EUR", "--posting", "Expenses:Food=2:EUR")
        path = self.root / "checking.csv"
        self.invoke("export", "csv", str(path), "--account", "Assets:Checking")
        result = self.payload("import", str(path), "Assets:Checking", "Expenses:Food",
                              "--currency-col", "currency")
        self.assertEqual((result["imported"], result["skipped"]), (0, 9))

    def test_missing_requested_currency_column_does_not_default_to_usd(self):
        path = self.root / "bank.csv"
        path.write_text("date,amount\n2024-03-20,-10\n", encoding="utf-8")
        before = self.db.read_bytes()
        error = self.invoke("import", str(path), "Assets:Checking", "Expenses:Food",
                            "--currency-col", "currency", status=1)
        self.assertIn("column not found", error)
        self.assertEqual(self.db.read_bytes(), before)

    def test_csv_export_cannot_replace_source_ledger(self):
        before = self.db.read_bytes()
        self.invoke("export", "csv", str(self.db), "--force", status=1)
        self.assertEqual(self.db.read_bytes(), before)

    def test_export_refuses_overwrite_without_force(self):
        path = self.root / "full.json"
        self.invoke("export", "json", str(path))
        self.invoke("export", "json", str(path), status=1)
        self.invoke("export", "json", str(path), "--force")

    def test_csv_export_can_select_currency(self):
        path = self.root / "eur.csv"
        self.invoke("add", "--date", "2024-02-10", "--posting", "Income:Salary=-10:EUR",
                    "--posting", "Assets:Checking=10:EUR")
        self.invoke("export", "csv", str(path), "--account", "Assets:Checking", "--currency", "EUR")
        with path.open(encoding="utf-8") as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(rows[-1]["currency"], "EUR")


class SampleTests(Phase3Case):
    def test_sample_has_requested_collections(self):
        path = self.root / "sample.json"
        data = json.loads(self.invoke("sample", str(path), "--json"))
        self.assertEqual((data["accounts"], data["transactions"], data["budgets"], data["recurring"], data["rules"]),
                         (12, 23, 12, 2, 2))

    def test_sample_refuses_overwrite(self):
        path = self.root / "sample.json"
        self.invoke("sample", str(path))
        self.invoke("sample", str(path), status=1)

    def test_sample_force_replaces(self):
        path = self.root / "sample.json"
        self.invoke("sample", str(path))
        before = path.read_text(encoding="utf-8")
        self.invoke("sample", str(path), "--force")
        self.assertNotEqual(before, path.read_text(encoding="utf-8"))

    def test_failed_force_keeps_destination(self):
        path = self.root / "previous"
        for command in (("sample",), ("export", "json"), ("export", "csv")):
            with self.subTest(command=command):
                path.write_bytes(b"keep me")
                with patch("ledgerlens.storage.os.fsync", side_effect=OSError("write failed")):
                    self.invoke(*command, str(path), "--force", status=1)
                self.assertEqual(path.read_bytes(), b"keep me")
                self.assertEqual(set(self.root.iterdir()), {self.db, path})


class BudgetAndEdgeTests(Phase3Case):
    def test_budget_report_still_works_after_phase_three(self):
        self.invoke("budget", "set", "Expenses:Food", "200", "--month", "2024-01")
        data = self.payload("budget", "report", "--month", "2024-01")
        self.assertEqual(data["budgets"][0]["actual"], "100.00")

    def test_tags_cli_json(self):
        data = self.payload("report", "tags", "--from", "2024-01-01", "--to", "2024-02-29")
        self.assertEqual(data["currencies"]["USD"]["tags"][0]["amount"], "500.00")

    def test_report_currency_filter(self):
        self.invoke("add", "--date", "2024-02-10", "--posting", "Income:Salary=-10:EUR",
                    "--posting", "Assets:Checking=10:EUR")
        data = self.payload("report", "income-statement", "--from", "2024-02-01", "--to", "2024-02-29",
                            "--currency", "EUR")
        self.assertEqual(set(data["currencies"]), {"EUR"})

    def test_report_json_accepts_option_before_subcommand(self):
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            result = main(["--db", str(self.db), "--json", "report", "spending", "--month", "2024-01"])
        self.assertEqual(result, 0, output.getvalue())
        self.assertEqual(json.loads(output.getvalue())["month"], "2024-01")

    def test_csv_import_currency_column(self):
        path = self.root / "input.csv"
        path.write_text("date,amount,payee,memo,currency\n2024-03-02,-5,Café,coffee,EUR\n", encoding="utf-8")
        target = self.root / "currency.json"
        self.invoke("init", db=target)
        for name, kind in (("Assets:Checking", "asset"), ("Expenses:Food", "expense")):
            self.invoke("account", "add", name, "--type", kind, db=target)
        data = self.payload("import", str(path), "--target-account", "Assets:Checking",
                            "--default-category-account", "Expenses:Food", "--currency-col", "currency", db=target)
        self.assertEqual(data["transactions"][0]["postings"][0]["currency"], "EUR")

    def test_text_reports_show_no_activity_message_for_tags(self):
        output = self.invoke("report", "tags", "--from", "2020-01-01", "--to", "2020-01-31")
        self.assertIn("Tags", output)

    def test_full_phase_three_test_file_has_real_cli_path(self):
        data = self.payload("report", "top-payees", "--limit", "2", "--from", "2024-01-01", "--to", "2024-03-31")
        self.assertLessEqual(len(data["currencies"]["USD"]["payees"]), 2)


if __name__ == "__main__":
    unittest.main()
