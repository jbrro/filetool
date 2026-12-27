import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal, localcontext
from pathlib import Path
from unittest.mock import patch

from ledgerlens.cli import main
from ledgerlens.dates import add_months, parse_date
from ledgerlens.ledger import Ledger
from ledgerlens.models import Account, Posting, Transaction
from ledgerlens.money import add_amounts, format_amount, parse_amount, parse_currency
from ledgerlens.storage import SCHEMA_VERSION, load_ledger, save_ledger


class MoneyTests(unittest.TestCase):
    def test_signed_amounts_are_decimal(self):
        self.assertEqual(parse_amount(" -.50 "), Decimal("-0.50"))
        self.assertEqual(parse_amount("+100.405"), Decimal("100.405"))
        self.assertIsInstance(parse_amount(5), Decimal)
        self.assertEqual(parse_amount("0"), 0)

    def test_amount_rejects_invalid_and_inexact_inputs(self):
        for value in ("", "1,200", "1_2", "1e2", "NaN", "Infinity", Decimal("-Inf"),
                      Decimal("NaN"), 1.2, True, None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_amount(value)

    def test_format_is_fixed_point_without_rounding(self):
        self.assertEqual(format_amount(0), "0.00")
        self.assertEqual(format_amount("-0.0"), "0.00")
        self.assertEqual(format_amount("13.5"), "13.50")
        self.assertEqual(format_amount("-0.0000700"), "-0.00007")
        self.assertEqual(format_amount(Decimal("2E+3")), "2000.00")

    def test_arithmetic_preserves_small_changes_under_low_precision(self):
        with localcontext() as context:
            context.prec = 2
            total = add_amounts(Decimal("999999999999999999999999999999"), Decimal("0.01"))
            self.assertEqual(total, Decimal("999999999999999999999999999999.01"))
            self.assertEqual(context.prec, 2)

    def test_currency_normalizes_ascii_only(self):
        self.assertEqual(parse_currency(" eUr "), "EUR")
        for value in ("", "USD1", "u2d", "€UR", "uſd", None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_currency(value)


class DateTests(unittest.TestCase):
    def test_strict_calendar_dates(self):
        self.assertEqual(parse_date("2000-02-29"), date(2000, 2, 29))
        for value in ("1900-02-29", "2023-02-29", "2024-2-01", "20240301", "2024-W09-2",
                      "2024-01-01T10:00", datetime(2024, 1, 1), None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_date(value)

    def test_leap_month_end_remains_anchored(self):
        february = add_months(date(2024, 1, 31), 1)
        self.assertEqual(february, date(2024, 2, 29))
        self.assertEqual(add_months(february, 1), date(2024, 3, 31))
        self.assertEqual(add_months(february, 12), date(2025, 2, 28))
        self.assertEqual(add_months(date(2023, 2, 28), 12), february)

    def test_explicit_anchor_restores_day_after_clamping(self):
        february = add_months(date(2023, 1, 30), 1)
        self.assertEqual(february, date(2023, 2, 28))
        self.assertEqual(add_months(february, 1, anchor_day=30), date(2023, 3, 30))

    def test_month_arithmetic_crosses_years_in_both_directions(self):
        start = date(2025, 1, 10)
        self.assertEqual(add_months(start, -13), date(2023, 12, 10))
        self.assertEqual(add_months(start, 0), start)
        self.assertEqual(add_months(start, 25), date(2027, 2, 10))

    def test_month_arithmetic_rejects_invalid_ranges(self):
        for months, anchor in ((1, 0), (1, 32), (False, None), (-1, None)):
            with self.subTest(months=months, anchor=anchor), self.assertRaises(ValueError):
                add_months(date.min, months, anchor)


class ModelTests(unittest.TestCase):
    def test_all_account_types_and_hierarchy(self):
        for kind in ("asset", "liability", "income", "expense", "equity"):
            account = Account("  Home:Main Bank:Café  ", kind)
            self.assertEqual(account.name, "Home:Main Bank:Café")
            self.assertFalse(account.closed)
        with self.assertRaises(ValueError):
            Account("Bank", "other")

    def test_invalid_account_components(self):
        for name in ("", " ", ":Food", "Food:", "Food::Rice", "Food: :Rice", "Food: Rice", "a\nb"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                Account(name, "expense")

    def test_zero_posting_is_invalid(self):
        for value in (0, "0.00", Decimal("-0")):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "zero"):
                Posting("Cash", value)

    def test_transaction_requires_multiple_balanced_postings(self):
        for postings in ([], [Posting("Cash", -1)], [Posting("Cash", -1), Posting("Food", ".99")]):
            with self.subTest(postings=postings), self.assertRaises(ValueError):
                Transaction(date.today(), postings)

    def test_balance_cannot_cross_currencies(self):
        with self.assertRaisesRegex(ValueError, "USD"):
            Transaction(date.today(), [Posting("Cash", -3), Posting("Food", 3, "EUR")])

    def test_split_with_multiple_currencies_and_metadata(self):
        postings = [Posting("Cash", "-.3", "usd"), Posting("Food", ".1"), Posting("Tax", ".2"),
                    Posting("Cash", -4, "eur"), Posting("Food", 4, "EUR")]
        item = Transaction("2024-01-31", postings, "Market", "Fruit", ["fresh", "tax", "fresh"], "pending")
        postings.clear()
        self.assertEqual(len(item.postings), 5)
        self.assertEqual(item.tags, ("fresh", "tax"))
        self.assertEqual(item.date, date(2024, 1, 31))
        self.assertEqual(item.to_dict()["postings"][0],
                         {"account": "Cash", "amount": "-0.30", "currency": "USD"})

    def test_transaction_rejects_malformed_metadata(self):
        postings = [Posting("Cash", -1), Posting("Food", 1)]
        for details in (dict(status="void"), dict(tags="x"), dict(tags=[" "]), dict(memo=3),
                        dict(id=""), dict(voided=1), dict(payee=None)):
            with self.subTest(details=details), self.assertRaises(ValueError):
                Transaction(date.today(), postings, **details)

    def test_no_residual_can_disappear_through_rounding(self):
        large = "1" + "0" * 35
        postings = [Posting("Cash", large), Posting("Tax", "0.01"), Posting("Food", "-" + large)]
        with self.assertRaisesRegex(ValueError, "0.01"):
            Transaction(date.today(), postings)


def sample_ledger():
    ledger = Ledger()
    ledger.add_account("Assets", "asset")
    ledger.add_account("Assets:Cash", "asset")
    ledger.add_account("Assets:Cash:Wallet", "asset")
    ledger.add_account("Assets:Cashback", "asset")
    ledger.add_account("Income:Salary", "income")
    ledger.add_account("Expenses:Food", "expense")
    return ledger


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.ledger = sample_ledger()

    def receive(self, amount="100.00", day="2024-01-01", **details):
        return self.ledger.transfer(day, "Income:Salary", "Assets:Cash", amount, **details)

    def test_account_listing_filters_and_sorts(self):
        self.ledger.close_account("Assets:Cash")
        names = [item.name for item in self.ledger.list_accounts(account_type="asset")]
        self.assertEqual(names, ["Assets", "Assets:Cash:Wallet", "Assets:Cashback"])
        self.assertEqual(len(self.ledger.list_accounts(include_closed=True)), 6)

    def test_duplicate_account_and_repeat_close_rejected(self):
        self.ledger.close_account("Assets:Cash")
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.ledger.add_account("Assets:Cash", "asset")
        with self.assertRaisesRegex(ValueError, "closed"):
            self.ledger.close_account("Assets:Cash")
        with self.assertRaisesRegex(ValueError, "unknown"):
            self.ledger.close_account("Missing")

    def test_close_preserves_history_but_blocks_new_postings(self):
        payment = self.receive()
        self.ledger.close_account("Assets:Cash")
        with self.assertRaisesRegex(ValueError, "closed"):
            self.receive("2")
        self.assertEqual(self.ledger.list_transactions(), [payment])
        self.assertEqual(self.ledger.balance("Assets:Cash"), {"USD": 100})

    def test_unknown_account_rejects_entire_split(self):
        postings = [Posting("Assets:Cash", -3), Posting("Expenses:Food", 1), Posting("Missing", 2)]
        with self.assertRaisesRegex(ValueError, "unknown"):
            self.ledger.add_transaction(Transaction(date.today(), postings))
        self.assertEqual(self.ledger.list_transactions(), [])

    def test_simple_transfer_requires_positive_amount(self):
        for amount in (0, "-0.01"):
            with self.subTest(amount=amount), self.assertRaises(ValueError):
                self.receive(amount)
        payment = self.receive("100.123", currency="eur")
        self.assertEqual(payment.postings[0], Posting("Income:Salary", "-100.123", "EUR"))
        self.assertEqual(payment.postings[1], Posting("Assets:Cash", "100.123", "EUR"))

    def test_duplicate_transaction_id_does_not_replace_original(self):
        payment = self.receive()
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.ledger.add_transaction(replace(payment, memo="second"))
        self.assertEqual(self.ledger.get_transaction(payment.id), payment)

    def test_void_retains_audit_record_and_removes_effect(self):
        payment = self.receive()
        voided = self.ledger.void_transaction(payment.id)
        self.assertTrue(voided.voided)
        self.assertEqual(self.ledger.get_transaction(payment.id).postings, payment.postings)
        self.assertEqual(self.ledger.list_transactions(include_voided=True), [voided])
        self.assertEqual(self.ledger.list_transactions(), [])
        self.assertEqual(self.ledger.register("Assets"), [])
        self.assertEqual(self.ledger.balance("Assets"), {})
        with self.assertRaisesRegex(ValueError, "already"):
            self.ledger.void_transaction(payment.id)
        with self.assertRaisesRegex(ValueError, "unknown"):
            self.ledger.void_transaction("missing")

    def test_balances_roll_up_exact_hierarchy_once(self):
        self.receive("20")
        self.ledger.transfer("2024-01-01", "Income:Salary", "Assets:Cash:Wallet", "3")
        self.ledger.transfer("2024-01-01", "Income:Salary", "Assets:Cashback", "5")
        totals = self.ledger.balances()
        self.assertEqual(totals["Assets"], {"USD": 28})
        self.assertEqual(totals["Assets:Cash"], {"USD": 23})
        self.assertEqual(self.ledger.balance("Assets:Cash", include_children=False), {"USD": 20})
        self.assertEqual(self.ledger.balance("Income"), {"USD": -28})
        with self.assertRaisesRegex(ValueError, "unknown"):
            self.ledger.balance("Asset")

    def test_balance_cutoff_currency_and_status(self):
        self.receive("0.01")
        self.receive("0.02", "2024-01-02", status="pending")
        self.receive("20", "2024-01-03", currency="JPY")
        self.assertEqual(self.ledger.balance("Assets", as_of="2024-01-02"), {"USD": Decimal(".03")})
        self.assertEqual(self.ledger.balance("Assets", status="cleared"),
                         {"USD": Decimal(".01"), "JPY": 20})
        self.assertEqual(self.ledger.balance("Assets", currency="jpy"), {"JPY": 20})

    def test_inclusive_filters_combine_and_results_are_stable(self):
        last = self.receive(day="2024-01-10", payee="Market")
        first = self.receive(payee="Market", tags=["work"], status="pending")
        second = self.receive(payee="Market", tags=["home"], status="pending")
        self.assertEqual(self.ledger.list_transactions(), [first, second, last])
        result = self.ledger.list_transactions(
            account="Assets", start="2024-01-01", end="2024-01-01", payee="ARK",
            tag="work", status="pending", currency="usd",
        )
        self.assertEqual(result, [first])
        self.assertEqual(self.ledger.list_transactions(account="Assets", include_children=False), [])
        with self.assertRaisesRegex(ValueError, "start"):
            self.ledger.list_transactions(start="2024-01-02", end="2024-01-01")

    def test_account_and_currency_must_match_same_posting(self):
        postings = [Posting("Assets:Cash", -1), Posting("Expenses:Food", 1),
                    Posting("Income:Salary", -3, "EUR"), Posting("Assets:Cashback", 3, "EUR")]
        self.ledger.add_transaction(Transaction(date.today(), postings))
        self.assertEqual(self.ledger.list_transactions(account="Assets:Cash", currency="EUR"), [])
        self.assertEqual(self.ledger.balance("Assets"), {"USD": -1, "EUR": 3})

    def test_register_uses_opening_balance_before_start(self):
        self.receive(day="2024-01-03", amount="10")
        self.receive(day="2024-01-01", amount="50")
        expense = self.ledger.transfer("2024-01-02", "Assets:Cash", "Expenses:Food", "20")
        entries = self.ledger.register("Assets", start="2024-01-02", end="2024-01-02")
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].transaction, expense)
        self.assertEqual((entries[0].amount, entries[0].balance), (-20, 30))

    def test_register_nets_internal_movements(self):
        self.receive()
        self.ledger.transfer("2024-01-10", "Assets:Cash", "Assets:Cash:Wallet", 10)
        entries = self.ledger.register("Assets:Cash")
        self.assertEqual([(row.amount, row.balance) for row in entries], [(100, 100), (0, 100)])
        direct = self.ledger.register("Assets:Cash", include_children=False)
        self.assertEqual(direct[-1].balance, 90)

    def test_register_keeps_currencies_separate_and_filters_pending(self):
        self.receive("8", currency="GBP")
        self.receive("12")
        self.receive("3", currency="GBP", status="pending")
        entries = self.ledger.register("Assets")
        self.assertEqual([(row.currency, row.balance) for row in entries],
                         [("GBP", 8), ("USD", 12), ("GBP", 11)])
        self.assertEqual(self.ledger.register("Assets", currency="gbp", status="cleared"), entries[:1])


class FileCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db = Path(directory.name) / "ledger.json"


class StorageTests(FileCase):
    def setUp(self):
        super().setUp()
        self.ledger = sample_ledger()
        self.payment = self.ledger.transfer(
            "2024-02-29", "Assets:Cash", "Expenses:Food", "3.045", "eur",
            payee="Café", memo="Lunch", tags=["meal"], status="pending",
        )
        save_ledger(self.db, self.ledger)

    def test_schema_and_decimal_round_trip(self):
        data = json.loads(self.db.read_text(encoding="utf-8"))
        self.assertIs(type(data["schema_version"]), int)
        self.assertEqual(data["schema_version"], SCHEMA_VERSION)
        self.assertEqual(data["transactions"][0]["postings"][0]["amount"], "-3.045")
        restored = load_ledger(self.db)
        self.assertEqual(restored.list_accounts(), self.ledger.list_accounts())
        self.assertEqual(restored.get_transaction(self.payment.id), self.payment)

    def test_closed_accounts_and_voided_history_survive_saves(self):
        self.ledger.close_account("Expenses:Food")
        save_ledger(self.db, self.ledger)
        restored = load_ledger(self.db)
        self.assertEqual(restored.balance("Expenses:Food"), {"EUR": Decimal("3.045")})
        voided = restored.void_transaction(self.payment.id)
        save_ledger(self.db, restored)
        self.assertEqual(load_ledger(self.db).get_transaction(self.payment.id), voided)

    def test_create_only_refuses_to_reset_a_ledger(self):
        original = self.db.read_bytes()
        with self.assertRaises(FileExistsError):
            save_ledger(self.db, Ledger(), create_only=True)
        self.assertEqual(self.db.read_bytes(), original)

    def assert_protected(self, contents):
        self.db.write_bytes(contents)
        with self.assertRaisesRegex(ValueError, "invalid ledger"):
            load_ledger(self.db)
        with self.assertRaisesRegex(ValueError, "invalid ledger"):
            save_ledger(self.db, Ledger())
        self.assertEqual(self.db.read_bytes(), contents)
        self.assertEqual(list(self.db.parent.iterdir()), [self.db])

    def test_invalid_bytes_json_and_duplicate_keys_are_protected(self):
        for contents in (b"", b"\xff", b"{", b"[]", b"{}",
                         b'{"schema_version":1,"accounts":[],"accounts":[],"transactions":[]}'):
            with self.subTest(contents=contents):
                self.assert_protected(contents)

    def test_invalid_schema_version_and_structure_are_protected(self):
        original = json.loads(self.db.read_bytes())
        for update in (dict(schema_version=SCHEMA_VERSION + 1), dict(schema_version=True), dict(schema_version=1.0),
                       dict(accounts={}), dict(transactions=None), dict(unrecognized=[])):
            with self.subTest(update=update):
                self.assert_protected(json.dumps({**original, **update}).encode())

    def test_inconsistent_history_cannot_be_overwritten(self):
        original = self.db.read_bytes()
        for problem in ("unbalanced", "unknown", "duplicate_id", "duplicate_account", "missing_field",
                        "invalid_amount", "invalid_closed", "invalid_status"):
            data = json.loads(original)
            transaction = data["transactions"][0]
            posting = transaction["postings"][0]
            if problem == "unbalanced":
                posting["amount"] = "-2"
            elif problem == "unknown":
                posting["account"] = "Missing"
            elif problem == "duplicate_id":
                data["transactions"].append(transaction)
            elif problem == "duplicate_account":
                data["accounts"].append(data["accounts"][0])
            elif problem == "missing_field":
                del transaction["id"]
            elif problem == "invalid_amount":
                posting["amount"] = -3.045
            elif problem == "invalid_closed":
                data["accounts"][0]["closed"] = "false"
            else:
                transaction["status"] = "unknown"
            with self.subTest(problem=problem):
                self.assert_protected(json.dumps(data).encode())

    def test_failed_write_or_replace_keeps_original_and_cleans_up(self):
        original = self.db.read_bytes()
        for step in ("os.fsync", "os.replace"):
            with self.subTest(step=step), patch("ledgerlens.storage." + step, side_effect=OSError):
                with self.assertRaises(OSError):
                    save_ledger(self.db, Ledger())
                self.assertEqual(self.db.read_bytes(), original)
                self.assertEqual(list(self.db.parent.iterdir()), [self.db])


class CliTests(FileCase):
    def invoke(self, *arguments, status=0):
        output, errors = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            try:
                result = main(["--db", str(self.db), *arguments])
            except SystemExit as error:
                result = error.code
        self.assertEqual(result, status, output.getvalue() + errors.getvalue())
        if status:
            self.assertEqual(output.getvalue(), "")
            return errors.getvalue()
        self.assertEqual(errors.getvalue(), "")
        return output.getvalue()

    def payload(self, *arguments):
        return json.loads(self.invoke(*arguments, "--json"))

    def purchase(self, *options, status=0):
        return self.invoke("add", "--from", "Assets:Cash", "--to", "Expenses:Food", "--amount", "4.25",
                           "--date", "2024-02-01", *options, status=status)

    def test_init_and_account_lifecycle(self):
        self.assertIn("init", self.invoke("list", status=1))
        self.assertFalse(self.db.exists())
        version = self.payload("init")["schema_version"]
        self.assertEqual(version, SCHEMA_VERSION)
        self.assertEqual(version, json.loads(self.db.read_bytes())["schema_version"])
        self.invoke("account", "add", "Cash", "--type", "asset")
        self.assertIn("Cash", self.invoke("account", "list"))
        self.invoke("account", "close", "Cash")
        self.assertEqual(self.payload("account", "list")["accounts"], [])
        result = json.loads(self.invoke("--json", "account", "list", "--all", "--type", "asset"))
        self.assertEqual(result["accounts"], [{"name": "Cash", "type": "asset", "closed": True}])
        self.assertIn("exists", self.invoke("init", status=1))

    def test_add_show_and_text_output(self):
        save_ledger(self.db, sample_ledger())
        item = json.loads(self.purchase("--payee", "Baker", "--memo", "Bread", "--tag", "food",
                                        "--tag", "work", "--status", "pending", "--json"))
        self.assertEqual(item["tags"], ["food", "work"])
        self.assertEqual(item["postings"][0]["amount"], "-4.25")
        self.assertEqual(self.payload("show", item["id"]), item)
        text = self.invoke("list")
        for fragment in (item["id"], "2024-02-01", "pending", "Baker", "Bread", "#food", "-4.25 USD"):
            self.assertIn(fragment, text)

    def test_split_formats_and_default_currency(self):
        save_ledger(self.db, sample_ledger())
        item = self.payload("add", "--currency", "eur", "--posting", "Assets:Cash", "-9.50",
                            "--posting", "Expenses:Food=7.25:EUR", "--posting", "Assets:Cash:Wallet=2.25")
        self.assertEqual([part["amount"] for part in item["postings"]], ["-9.50", "7.25", "2.25"])
        self.assertEqual(self.payload("balance", "Assets:Cash")["balances"], {"Assets:Cash": {"EUR": "-7.25"}})
        self.assertIn("-9.50 EUR", self.invoke("balance", "Assets:Cash", "--no-children"))

    def test_multiple_currencies_in_one_transaction(self):
        save_ledger(self.db, sample_ledger())
        self.invoke("add", "--posting", "Assets:Cash", "-10", "USD",
                    "--posting", "Expenses:Food", "10", "USD",
                    "--posting", "Assets:Cash", "-3", "CAD", "--posting", "Expenses:Food", "3", "CAD")
        totals = self.payload("balance", "Assets")["balances"]["Assets"]
        self.assertEqual(totals, {"CAD": "-3.00", "USD": "-10.00"})
        entries = self.payload("register", "Assets", "--currency", "CAD")["entries"]
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["balance"], "-3.00")

    def test_list_filters_are_read_only(self):
        save_ledger(self.db, sample_ledger())
        self.purchase("--payee", "Deli", "--tag", "trip", "--status", "pending")
        self.purchase("--payee", "Other")
        original = self.db.read_bytes()
        items = self.payload("list", "--from", "2024-02-01", "--to", "2024-02-01", "--account", "Assets",
                             "--currency", "usd", "--payee", "EL", "--tag", "trip", "--status", "pending")
        self.assertEqual([item["payee"] for item in items["transactions"]], ["Deli"])
        self.assertEqual(self.payload("list", "--start", "2024-02-02")["transactions"], [])
        self.assertEqual(self.db.read_bytes(), original)

    def test_balance_as_of_and_register_opening_balance(self):
        save_ledger(self.db, sample_ledger())
        self.invoke("add", "--date", "2024-01-31", "--from", "Income:Salary", "--to", "Assets:Cash",
                    "--amount", "50")
        self.purchase("--status", "pending")
        self.assertIn("50.00 USD", self.invoke("balance", "Assets", "--as-of", "2024-01-31"))
        self.assertIn("50.00 USD", self.invoke("balance", "Assets", "--status", "cleared"))
        entries = self.payload("register", "Assets", "--start", "2024-02-01")["entries"]
        self.assertEqual(len(entries), 1)
        self.assertEqual((entries[0]["amount"], entries[0]["balance"]), ("-4.25", "45.75"))
        self.assertIn("balance 45.75 USD", self.invoke("register", "Assets"))

    def test_void_and_show_audit_history(self):
        save_ledger(self.db, sample_ledger())
        identifier = json.loads(self.purchase("--json"))["id"]
        self.assertTrue(self.payload("void", identifier)["voided"])
        self.assertEqual(self.payload("list")["transactions"], [])
        self.assertEqual(self.payload("register", "Assets")["entries"], [])
        self.assertTrue(self.payload("show", identifier)["voided"])
        self.assertIn("VOID", self.invoke("list", "--all"))
        self.assertIn("already", self.invoke("void", identifier, status=1))
        self.assertIn("unknown", self.invoke("show", "missing", status=1))

    def test_invalid_arguments_exit_two_without_modification(self):
        save_ledger(self.db, sample_ledger())
        original = self.db.read_bytes()
        for args in (("add", "--from", "Assets:Cash"), ("list", "--start", "2024-02-30"),
                     ("account", "add", "New", "--type", "other"), ("add", "--amount", "NaN"),
                     ("add", "--posting", "Assets:Cash=-5", "--amount", "5")):
            with self.subTest(args=args):
                self.assertIn("error", self.invoke(*args, status=2))
                self.assertEqual(self.db.read_bytes(), original)

    def test_invalid_postings_and_closed_accounts_do_not_write(self):
        save_ledger(self.db, sample_ledger())
        original = self.db.read_bytes()
        for value in ("1", "0", "2:EUR", "oops"):
            with self.subTest(value=value):
                self.invoke("add", "--posting", "Assets:Cash=-2", "--posting", "Expenses:Food=" + value,
                            status=1)
                self.assertEqual(self.db.read_bytes(), original)
        self.invoke("account", "close", "Expenses:Food")
        closed = self.db.read_bytes()
        self.assertIn("closed", self.purchase(status=1))
        self.assertEqual(self.db.read_bytes(), closed)

    def test_corrupt_ledger_survives_init_and_mutating_commands(self):
        self.db.write_bytes(b"broken")
        for args in (("init",), ("account", "add", "Cash", "--type", "asset"), ("void", "bad")):
            with self.subTest(args=args):
                self.invoke(*args, status=1)
                self.assertEqual(self.db.read_bytes(), b"broken")
