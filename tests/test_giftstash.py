import csv
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from giftstash.cli import main
from giftstash.models import Gift, Idea, Occasion, Person, cents, money, number, parse_date, positive_int, similar_title
from giftstash.storage import CSV_FIELDS, Database, load_database, write_database


TODAY = date(2026, 12, 28)


def day(offset):
    return TODAY + timedelta(days=offset)


class ModelTests(unittest.TestCase):
    def test_strict_dates(self):
        self.assertEqual(parse_date("2024-02-29"), date(2024, 2, 29))
        for value in ("2023-02-29", "20260212", "2026-W01-1", "2026-2-01", "2026-04-31", "", None, 0):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "YYYY-MM-DD"):
                parse_date(value)

    def test_integer_arguments(self):
        self.assertEqual(number("0"), 0)
        self.assertEqual(positive_int("12"), 12)
        with self.assertRaises(ValueError):
            positive_int("0")
        for value in ("-1", "+1", "", " 4", "4.0", "1_0", "１", True):
            with self.subTest(value=value), self.assertRaises(ValueError):
                number(value)

    def test_money_is_exact(self):
        self.assertEqual([cents(value) for value in ("0", "0.01", "1.2", "29.99", "45")], [0, 1, 120, 2999, 4500])
        self.assertEqual(money(cents("9007199254740993.01")), "$9007199254740993.01")
        self.assertEqual(money(0), "$0.00")
        self.assertEqual(money(None), "-")

    def test_rejects_invalid_money(self):
        for value in ("-1", "-0", "+2", "1.", ".50", "0.123", "1e3", "nan", "1,000", " $3", "３", "", 3.0):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "amount"):
                cents(value)

    def test_person_fields(self):
        person = Person(1, "Li", notes="one\r\ntwo\t☃")
        for changes in ({"id": True}, {"id": 0}, {"name": ""}, {"name": " Li"}, {"relationship": "two\nlines"},
                        {"notes": "\x00"}, {"birthday": 0}, {"birthday": "02-30"}, {"birthday": "2001-02-29"},
                        {"budget_cents": False}, {"birthday_lead": -1}, {"archived": 1}, {"birthday_budget_cents": 0}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(person, **changes)

    def test_idea_fields_and_purchase_consistency(self):
        idea = Idea(1, 1, "Book")
        for changes in ({"person_id": False}, {"title": ""}, {"source": []}, {"detail": "\t"}, {"why": None},
                        {"occasion": " birthday"}, {"status": "sold"}, {"status": []}, {"estimate_cents": -1},
                        {"status": "bought"}, {"status": "wrapped", "bought_on": TODAY}, {"hiding": "loft"},
                        {"paid_cents": 40}, {"bought_on": TODAY, "paid_cents": 40}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(idea, **changes)

    def test_gift_fields(self):
        gift = Gift(1, TODAY, "host", 0)
        for changes in ({"idea_id": -1}, {"given_on": datetime(2026, 12, 28)}, {"occasion": ""},
                        {"actual_cents": True}, {"actual_cents": None}, {"actual_cents": -1}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(gift, **changes)

    def test_occasion_fields(self):
        event = Occasion(1, "Party", "01-01")
        for changes in ({"label": ""}, {"when": "02-31"}, {"when": "2025-02-29"}, {"when": "2-01"},
                        {"lead": True}, {"lead": -1}, {"lead": 10**10}, {"budget_cents": 3.5}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(event, **changes)

    def test_leap_day_is_observed_in_february(self):
        event = Occasion(1, "birthday", "02-29")
        self.assertEqual(list(event.dates(date(2023, 2, 28), 734)),
                         [date(2023, 2, 28), date(2024, 2, 29), date(2025, 2, 28)])
        self.assertEqual(next(event.dates(date(2099, 3, 1))), date(2100, 2, 28))

    def test_annual_dates_and_buy_by_cross_year_end(self):
        event = Occasion(1, "winter", "01-01", 7)
        self.assertEqual(list(event.dates(TODAY, 4)), [])
        self.assertEqual(list(event.dates(TODAY, 5)), [day(4)])
        self.assertEqual(event.buy_by(day(4)), day(-3))
        self.assertEqual(list(event.dates(date.max, 10)), [])

    def test_one_off_never_repeats(self):
        event = Occasion(1, "wedding", str(TODAY), 0)
        self.assertEqual(list(event.dates(TODAY, 900)), [TODAY])
        self.assertEqual(list(event.dates(day(1))), [])
        self.assertEqual(event.buy_by(TODAY), TODAY)

    def test_purchase_transition_is_pure_and_zero_is_a_real_price(self):
        idea = Idea(1, 1, "Handmade scarf", 2500)
        bought, gift = idea.advance("bought", TODAY, price=0, hiding="bag")
        self.assertIsNone(gift)
        self.assertEqual(idea.status, "idea")
        given, gift = bought.advance("given", TODAY)
        self.assertEqual(given.hiding, "bag")
        self.assertEqual(gift, Gift(1, TODAY, "other", 0))

    def test_title_similarity(self):
        for left, right in (("Tea-set!", "TEA   SET"), ("T-shirt", "Tshirt"), ("Straße", "STRASSE"), ("Ｔｅａ", "tea"),
                            ("Art book", "New art book"), ("Blue wool socks", "socks blue wool")):
            with self.subTest(left=left):
                self.assertTrue(similar_title(left, right))
        for left, right in (("Blue pen", "Blue bag"), ("Pen", "Pen set"), ("🍎", "🍌"), ("tea", "teapot")):
            with self.subTest(left=left):
                self.assertFalse(similar_title(left, right))


class GiftStashCase(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(sandbox.cleanup)
        self.base = Path(sandbox.name)
        self.db = self.base / "gifts.json"
        self.copy = self.base / "copy.json"
        self.csv = self.base / "gifts.csv"

    def invoke(self, *arguments, status=0, db=None, today=TODAY):
        output = io.StringIO()
        errors = io.StringIO()
        argv = ["--db", str(db or self.db), "--today", str(today), *map(str, arguments)]
        with redirect_stdout(output), redirect_stderr(errors):
            try:
                result = main(argv)
            except SystemExit as error:
                result = error.code
        self.assertEqual(result, status, output.getvalue() + errors.getvalue())
        if status:
            self.assertEqual(output.getvalue(), "")
            self.assertIn("giftstash", errors.getvalue())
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


class PersonTests(GiftStashCase):
    def test_missing_database_stays_missing_on_reads(self):
        for command, section in (("list", "people"), ("upcoming", "occasions"), ("ideas", "ideas"), ("history", "history")):
            self.assertEqual(self.report(command), {"as_of": str(TODAY), section: []})
            self.assertIn("No matching records", self.invoke(command))
        stats = self.report("stats")
        self.assertIsNone(stats["average_gift_cents"])
        self.assertEqual(stats["spent_cents"], 0)
        self.assertFalse(self.db.exists())

    def test_global_options_before_and_after_commands(self):
        self.report("add", "Lee", "--db", self.copy, "--birthday", "01-01")
        result = json.loads(self.invoke("list", "--db", self.copy, "--today", "2027-01-02", "--json"))
        self.assertEqual(result["as_of"], "2027-01-02")
        self.assertEqual(result["people"][0]["next_date"], "2028-01-01")
        self.assertFalse(self.db.exists())

    def test_capture_with_just_a_name_and_title(self):
        self.invoke("add", "  Lee Sun ")
        self.assertEqual(self.invoke("idea", "LEE SUN", "Mug"), "idea 1 for Lee Sun: Mug (idea)\n")
        self.assertEqual(self.report("list")["people"][0]["live_ideas"], 1)
        self.assertIsNone(self.report("ideas")["ideas"][0]["price_cents"])

    def test_names_are_unique_including_archives_and_edits(self):
        self.invoke("add", "Straße")
        self.invoke("archive", "strasse")
        self.assertIn("duplicate person", self.unchanged("add", " STRASSE "))
        self.invoke("add", "Alex")
        self.unchanged("edit", "Alex", "--name", "straße")

    def test_rename_preserves_links_and_optional_fields_can_be_cleared(self):
        self.invoke("add", "Pat", "--relationship", "cousin", "--notes", "Crafts", "--birthday", "06-30",
                    "--budget", "35.09", "--birthday-budget", "45", "--birthday-lead", 5)
        self.invoke("idea", "Pat", "Yarn")
        self.invoke("edit", "pat", "--name", "Patty", "--notes", "", "--birthday", "", "--budget", "")
        result = self.report("show", "Patty")
        self.assertEqual(result["person"]["relationship"], "cousin")
        self.assertEqual(result["person"]["notes"], "")
        self.assertIsNone(result["person"]["budget_cents"])
        self.assertIsNone(result["person"]["birthday_budget_cents"])
        self.assertEqual(result["occasions"], [])
        self.assertEqual(result["ideas"]["idea"][0]["name"], "Patty")

    def test_invalid_person_edits_do_not_write(self):
        self.invoke("add", "Lee")
        self.unchanged("edit", "Lee")
        self.unchanged("edit", "Lee", "--birthday", "2026-02-29")
        self.unchanged("edit", "Lee", "--birthday", day(1))
        self.unchanged("edit", "Lee", "--birthday-budget", 10)
        self.unchanged("edit", "Lee", "--name", " ", status=2)
        self.unchanged("add", "Kim", "--budget", "-1", status=2)

    def test_archive_filters_and_restoration(self):
        self.invoke("sample")
        original = self.report("stats")
        self.invoke("archive", "Maya")
        for command, section in (("list", "people"), ("upcoming", "occasions")):
            self.assertEqual(len(self.report(command)[section]), 2)
            self.assertEqual(len(self.report(command, "--all")[section]), 3)
        self.assertEqual(self.report("stats", "--all"), original)
        self.assertEqual(self.report("stats")["spent_cents"], 3250)
        self.assertTrue(self.report("show", "Maya")["person"]["archived"])
        self.assertEqual(len(self.report("history", "Maya")["history"]), 1)
        self.invoke("unarchive", "Maya")
        self.assertEqual(self.report("stats"), original)

    def test_remove_requires_confirmation_and_cascades_only_that_person(self):
        self.invoke("sample")
        self.invoke("occasion", "Maya", "trip", "04-06")
        self.unchanged("remove", "Maya", status=2)
        self.invoke("remove", "Maya", "--yes")
        data = self.data()
        self.assertEqual([idea["id"] for idea in data["ideas"]], [3])
        self.assertEqual([event["person_id"] for event in data["occasions"]], [2, 3])
        self.assertEqual(data["history"], [])
        self.assertEqual(self.report("add", "Maya")["person"]["id"], 4)
        self.assertEqual(self.report("idea", "Maya", "Book")["idea"]["id"], 4)

    def test_unknown_references(self):
        self.invoke("add", "Lee")
        for args in (("idea", "Kai", "Book"), ("show", "Kai"), ("ideas", "--person", "Kai"),
                     ("history", "Kai"), ("occasion", "Kai", "wedding", "05-09"), ("archive", "Kai")):
            with self.subTest(args=args):
                self.assertIn("unknown person", self.unchanged(*args))
        self.assertIn("unknown idea", self.unchanged("status", 3, "shortlisted"))

    def test_sample_is_relative_and_protected(self):
        self.invoke("sample", self.copy)
        self.assertFalse(self.db.exists())
        self.assertEqual(self.report("upcoming", db=self.copy)["occasions"][0]["days_left"], 5)
        self.invoke("add", "Lee")
        self.assertIn("--force", self.unchanged("sample"))
        self.invoke("sample", "--force")
        self.assertEqual(self.db.read_bytes(), self.copy.read_bytes())


class CalendarTests(GiftStashCase):
    def test_birthday_age_and_overrides_on_observed_day(self):
        self.invoke("add", "Lee", "--birthday", "2000-02-29", "--budget", 30, "--birthday-budget", 0,
                    "--birthday-lead", 3)
        result = self.report("upcoming", today=date(2027, 2, 28))["occasions"][0]
        self.assertEqual((result["date"], result["age"], result["days_left"]), ("2027-02-28", 27, 0))
        self.assertEqual((result["budget_cents"], result["buy_by"]), (0, "2027-02-25"))
        self.assertTrue(result["overdue_to_buy"])
        self.assertIn("birthday (28)", self.invoke("upcoming", today=date(2028, 2, 1)))

    def test_next_occasion_and_no_birthday_year(self):
        self.invoke("add", "Lee", "--birthday", "01-03", "--budget", 9)
        self.invoke("occasion", "Lee", "party", day(-1))
        self.invoke("occasion", "Lee", "visit", day(2))
        self.assertEqual(self.report("list")["people"][0]["next_occasion"], "visit")
        events = self.report("upcoming")["occasions"]
        self.assertEqual([row["days_left"] for row in events], [2, 6])
        self.assertIsNone(events[1]["age"])
        self.assertEqual(events[1]["budget_cents"], 900)
        self.assertEqual(len(self.report("show", "Lee")["occasions"]), 3)

    def test_window_bounds_order_and_buy_by_today(self):
        self.invoke("add", "Zee", "--birthday", "12-28", "--birthday-lead", 0)
        self.invoke("add", "Ali")
        self.invoke("occasion", "Ali", "visit", day(4), "--lead", 4)
        self.invoke("occasion", "Ali", "dinner", TODAY, "--lead", 1)
        events = self.report("upcoming", "--days", 4)["occasions"]
        self.assertEqual([row["name"] for row in events], ["Ali", "Zee"])
        self.assertTrue(events[0]["overdue_to_buy"])
        self.assertFalse(events[1]["overdue_to_buy"])
        self.assertFalse(self.report("upcoming", "--days", 5)["occasions"][-1]["overdue_to_buy"])
        self.assertIn("NO IDEAS", self.invoke("upcoming"))

    def test_replace_and_remove_custom_schedule_keep_ideas(self):
        self.invoke("add", "Lee")
        self.invoke("idea", "Lee", "Bag", "--occasion", "visit")
        self.invoke("occasion", "Lee", "visit", "01-02")
        self.unchanged("occasion", "Lee", "VISIT", day(5))
        self.invoke("occasion", "Lee", "Visit", day(9), "--replace", "--budget", "9.95")
        self.assertEqual(self.report("upcoming")["occasions"][0]["budget_cents"], 995)
        self.unchanged("remove-occasion", "Lee", "visit", status=2)
        self.invoke("remove-occasion", "Lee", "visit", "--yes")
        self.unchanged("remove-occasion", "Lee", "visit", "--yes")
        self.assertEqual(self.report("upcoming")["occasions"], [])
        self.assertEqual(self.report("ideas")["ideas"][0]["occasion"], "visit")

    def test_invalid_schedules_and_dates(self):
        self.invoke("add", "Lee")
        self.unchanged("occasion", "Lee", "Birthday", "05-01")
        self.unchanged("occasion", "Lee", "event", "05-32")
        self.unchanged("occasion", "Lee", "event", "05-03", "--lead", -1, status=2)
        self.unchanged("upcoming", "--days", 0, status=2)
        self.unchanged("list", "--today", "2026-04-31", status=2)

    def test_aggregate_purchases_apply_to_next_occurrence_only(self):
        self.invoke("add", "Lee", "--birthday", "01-01", "--budget", 20)
        for index, title in enumerate(("Hat", "Scarf"), 1):
            self.invoke("idea", "Lee", title, "--occasion", "Birthday")
            self.invoke("status", index, "bought", "--price", "10.01")
        first, second = self.report("upcoming", "--days", 400)["occasions"]
        self.assertTrue(first["over_budget"])
        self.assertFalse(first["overdue_to_buy"])
        self.assertEqual(first["spent_cents"], 2002)
        self.assertEqual(second["spent_cents"], 0)
        self.assertFalse(second["purchased"])
        self.assertEqual(second["live_ideas"], 2)

    def test_unrelated_live_idea_does_not_clear_buy_reminder(self):
        self.invoke("add", "Lee", "--birthday", "01-01")
        self.invoke("idea", "Lee", "Scarf", "--occasion", "christmas")
        self.invoke("status", 1, "wrapped", "--price", 12)
        event = self.report("upcoming")["occasions"][0]
        self.assertTrue(event["overdue_to_buy"])
        self.assertFalse(event["no_ideas"])
        self.assertEqual(event["spent_cents"], 0)

    def test_early_gift_clears_reminder_and_uses_final_price(self):
        self.invoke("sample")
        self.invoke("status", 2, "bought", "--price", 30)
        self.invoke("status", 2, "given", "--price", 46)
        event = self.report("upcoming")["occasions"][0]
        self.assertTrue(event["given"])
        self.assertFalse(event["overdue_to_buy"])
        self.assertFalse(event["purchased"])
        self.assertTrue(event["over_budget"])
        self.assertEqual(event["spent_cents"], 4600)
        self.assertIn("GIVEN", self.invoke("upcoming"))

    def test_last_years_gift_never_covers_next_birthday_even_with_long_lead(self):
        self.invoke("sample")
        self.invoke("edit", "Maya", "--birthday-lead", 400)
        event = self.report("upcoming")["occasions"][0]
        self.assertFalse(event["given"])
        self.assertTrue(event["overdue_to_buy"])
        self.assertEqual(event["spent_cents"], 0)

    def test_unrepresentable_buy_by_dates_never_get_saved(self):
        self.invoke("add", "Lee")
        self.assertIn("buy-by", self.unchanged("occasion", "Lee", "party", "01-01", "--lead", 1000000))
        self.unchanged("edit", "Lee", "--birthday", "01-01", "--birthday-lead", 1000000)
        self.unchanged("occasion", "Lee", "party", "0001-01-01", "--lead", 1)


class IdeaTests(GiftStashCase):
    def setUp(self):
        super().setUp()
        self.invoke("add", "Lin", "--budget", "18")
        self.invoke("idea", "Lin", "Tea set", "--price", "12.50", "--occasion", "wedding", "--source", "Market",
                    "--why", "Loves oolong", "--detail", "Blue, 2 cups")

    def test_full_pipeline_keeps_estimate_purchase_and_actual(self):
        self.invoke("status", 1, "shortlisted")
        self.invoke("status", 1, "bought", "--price", "17.98", "--hide", "Desk", "--date", day(-2))
        self.invoke("status", 1, "wrapped", "--hide", "Attic")
        result = self.report("status", 1, "given", "--occasion", "housewarming", "--price", "19.02")
        self.assertEqual(result["gift"], {"idea_id": 1, "given_on": str(TODAY), "occasion": "housewarming",
                                          "actual_cents": 1902})
        idea = self.report("show", "Lin")["ideas"]["given"][0]
        self.assertEqual((idea["estimate_cents"], idea["paid_cents"], idea["price_cents"]), (1250, 1798, 1902))
        self.assertEqual((idea["bought_on"], idea["hiding"]), (str(day(-2)), "Attic"))
        self.assertEqual(self.report("list")["people"][0]["live_ideas"], 0)
        self.assertIn("Loves oolong", self.invoke("show", "Lin"))

    def test_purchase_defaults_to_today_and_price_carries_over(self):
        self.invoke("status", 1, "bought", "--price", "15", "--hide", "Shelf", "--occasion", "host")
        row = self.report("status", 1, "wrapped")["idea"]
        self.assertEqual((row["bought_on"], row["hiding"]), (str(TODAY), "Shelf"))
        gift = self.report("status", 1, "given")["gift"]
        self.assertEqual((gift["actual_cents"], gift["occasion"]), (1500, "host"))

    def test_no_backwards_same_or_post_given_transitions(self):
        self.invoke("status", 1, "bought", "--price", "15")
        self.unchanged("status", 1, "bought", "--price", 7)
        self.unchanged("status", 1, "shortlisted")
        self.invoke("status", 1, "given")
        for state in ("given", "dropped", "wrapped", "bought", "shortlisted"):
            self.assertIn("cannot move", self.unchanged("status", 1, state))
        self.assertEqual(len(self.report("history")["history"]), 1)

    def test_dropped_is_terminal_excluded_from_live_and_spent(self):
        self.invoke("status", 1, "bought", "--price", 10)
        self.invoke("status", 1, "dropped")
        self.unchanged("status", 1, "given")
        stats = self.report("stats")
        self.assertEqual(stats["ideas_by_status"]["dropped"], 1)
        self.assertEqual(stats["spent_cents"], 0)
        self.assertEqual(stats["people_without_ideas"], ["Lin"])

    def test_estimates_are_not_silent_actual_prices(self):
        for state in ("bought", "wrapped", "given"):
            self.assertIn("--price", self.unchanged("status", 1, state))
        self.unchanged("status", 1, "given", "--price", "-1", status=2)
        self.unchanged("idea", "Lin", "Milk", "--price", "1.001", status=2)

    def test_invalid_status_or_unrelated_options(self):
        self.unchanged("status", 1, "packed", status=2)
        self.unchanged("ideas", "--status", "finished", status=2)
        self.unchanged("status", 1, "shortlisted", "--price", 1)
        self.unchanged("status", 1, "dropped", "--occasion", "host")
        self.unchanged("status", 1, "given", "--price", 1, "--hide", "closet")

    def test_dates_cannot_be_future_or_out_of_order(self):
        for state in ("bought", "given"):
            self.assertIn("future", self.unchanged("status", 1, state, "--price", 1, "--date", day(1)))
        self.invoke("status", 1, "bought", "--price", 10, "--date", day(-2))
        self.unchanged("status", 1, "wrapped", "--date", TODAY)
        self.assertIn("before purchase", self.unchanged("status", 1, "given", "--date", day(-3)))

    def test_duplicate_warnings_are_nonblocking_at_each_stage(self):
        self.invoke("status", 1, "given", "--price", 18, "--date", day(-400))
        added = self.report("idea", "lin", "TEA-set!")
        self.assertIn(str(day(-400)), added["warnings"][0])
        self.assertIn("WARNING: Possible repeat", self.invoke("status", 2, "shortlisted"))
        bought = self.report("status", 2, "bought", "--price", 20)
        self.assertIn("Tea set", bought["warnings"][0])
        self.assertEqual(self.report("ideas", "--status", "bought")["ideas"][0]["id"], 2)

    def test_duplicate_checks_only_given_for_the_same_person(self):
        self.assertEqual(self.report("idea", "Lin", "Tea set")["warnings"], [])
        self.invoke("status", 1, "given", "--price", 12)
        self.invoke("add", "Ali")
        self.assertEqual(self.report("idea", "Ali", "Tea set")["warnings"], [])
        self.assertEqual(self.report("idea", "Lin", "Tea mug")["warnings"], [])
        self.assertIn("already gave", self.invoke("idea", "Lin", "Ceramic tea set"))

    def test_history_backfill_is_sorted_and_filtered(self):
        self.invoke("status", 1, "given", "--price", 4, "--date", day(-5))
        self.invoke("idea", "Lin", "Pen")
        self.invoke("status", 2, "given", "--price", 0, "--date", day(-30))
        self.invoke("add", "Sam")
        self.invoke("idea", "Sam", "Book")
        self.invoke("status", 3, "given", "--price", 11)
        self.assertEqual([row["idea_id"] for row in self.report("history")["history"]], [3, 1, 2])
        self.assertEqual([row["idea_id"] for row in self.report("history", "lin")["history"]], [1, 2])
        self.assertIn("$0.00", self.invoke("history", "Lin"))


class ReportTests(GiftStashCase):
    def setUp(self):
        super().setUp()
        self.invoke("sample")

    def test_all_read_commands_are_read_only_and_dated(self):
        original = self.db.read_bytes()
        for args in (("list",), ("ideas",), ("history",), ("show", "Maya"), ("upcoming",), ("stats",), ("search", "tea")):
            with self.subTest(args=args):
                self.assertEqual(self.report(*args)["as_of"], str(TODAY))
                self.assertTrue(self.invoke(*args).strip())
                self.assertEqual(self.db.read_bytes(), original)

    def test_idea_filters_combine_and_ignore_case(self):
        self.invoke("idea", "Maya", "Pen", "--price", "14.95", "--occasion", "thank-you")
        self.invoke("idea", "Maya", "Unknown price", "--occasion", "birthday")
        self.invoke("idea", "Leo", "Card", "--price", "1", "--occasion", "birthday")
        rows = self.report("ideas", "--person", "MAYA", "--status", "idea", "--max-price", "14.95",
                           "--occasion", "Birthday")["ideas"]
        self.assertEqual([row["id"] for row in rows], [2])
        self.assertEqual((rows[0]["source"], rows[0]["detail"]), ("Art shop", "A6"))
        self.assertEqual(self.report("ideas", "--person", "Maya", "--max-price", "14.94")["ideas"], [])

    def test_price_filters_prefer_final_then_paid_over_estimate(self):
        self.assertEqual(self.report("ideas", "--status", "bought", "--max-price", 30)["ideas"], [])
        self.invoke("status", 3, "given", "--price", 0, "--occasion", "Host")
        rows = self.report("ideas", "--max-price", 0, "--occasion", "host")["ideas"]
        self.assertEqual([row["title"] for row in rows], ["Linen tea towels"])

    def test_search_people_notes_and_idea_fields(self):
        for query in ("MAYA", "sister", "Hikes"):
            result = self.report("search", query)
            self.assertEqual([person["name"] for person in result["people"]], ["Maya"])
            self.assertEqual([idea["id"] for idea in result["ideas"]], [1, 2])
        for query, expected in (("pocket", 2), ("day PACK", 2), ("a6", 2), ("shop", 2), ("closet", 3)):
            self.assertEqual([row["id"] for row in self.report("search", query)["ideas"]], [expected])
        self.assertEqual(self.report("search", "missing")["ideas"], [])
        self.unchanged("search", "  ", status=2)

    def test_stats_status_counts_spending_and_budget_flags(self):
        stats = self.report("stats")
        self.assertEqual(stats["ideas_by_status"], {"idea": 1, "shortlisted": 0, "bought": 1, "wrapped": 0,
                                                   "given": 1, "dropped": 0})
        self.assertEqual(stats["by_person_cents"], {"Maya": 2800, "Leo": 3250, "Nora": 0})
        self.assertEqual(stats["by_occasion_cents"], {"birthday": 2800, "housewarming": 3250})
        self.assertEqual(stats["average_gift_cents"], 2800)
        self.assertEqual(stats["spent_this_year_cents"], 6050)
        self.assertEqual(stats["people_without_ideas"], ["Nora"])
        self.assertEqual([row["idea_id"] for row in stats["over_budget"]], [3])
        self.assertIn("OVER BUDGET", self.invoke("upcoming"))
        self.assertIn("$32.50 vs $30.00", self.invoke("stats"))

    def test_given_spending_uses_actual_price_without_double_counting(self):
        self.invoke("status", 3, "given", "--price", "29.99")
        self.invoke("status", 2, "given", "--price", "45.01", "--occasion", "BIRTHDAY")
        stats = self.report("stats")
        self.assertEqual(stats["spent_cents"], 10300)
        self.assertEqual(stats["by_occasion_cents"]["birthday"], 7301)
        self.assertEqual([row["idea_id"] for row in stats["over_budget"]], [2])
        self.assertEqual(self.report("show", "Maya")["spent_cents"], 7301)

    def test_average_rounds_half_up_and_spending_uses_purchase_year(self):
        self.invoke("status", 3, "given", "--price", "31.01", today=day(5))
        stats = self.report("stats", today=day(5))
        self.assertEqual(stats["average_gift_cents"], 2951)
        self.assertEqual(stats["spent_this_year_cents"], 0)
        self.invoke("status", 2, "given", "--price", "8.99", today=day(5))
        self.assertEqual(self.report("stats", today=day(5))["spent_this_year_cents"], 899)

    def test_stats_calendar_cutoffs(self):
        for offset in (29, 30, 89, 90):
            self.invoke("occasion", "Nora", f"Party {offset}", day(offset))
        stats = self.report("stats")
        self.assertEqual((stats["occasions_30d"], stats["occasions_90d"]), (4, 6))

    def test_free_purchase_with_zero_budget_is_not_over_or_overdue(self):
        self.invoke("edit", "Maya", "--birthday-budget", 0)
        self.invoke("status", 2, "bought", "--price", 0)
        event = self.report("upcoming")["occasions"][0]
        self.assertTrue(event["purchased"])
        self.assertFalse(event["over_budget"])
        self.assertFalse(event["overdue_to_buy"])

    def test_untagged_purchases_do_not_inherit_an_occasion_named_other(self):
        self.invoke("add", "Eden", "--budget", 10)
        self.invoke("occasion", "Eden", "other", day(2), "--budget", 50)
        self.invoke("idea", "Eden", "Book")
        self.invoke("status", 4, "bought", "--price", 11)
        self.invoke("idea", "Eden", "Map", "--occasion", "Other")
        self.invoke("status", 5, "wrapped", "--price", 12)
        stats = self.report("stats")
        self.assertEqual(stats["by_occasion_cents"]["other"], 2300)
        flagged = [row for row in stats["over_budget"] if row["name"] == "Eden"]
        self.assertEqual([(row["title"], row["budget_cents"]) for row in flagged], [("Book", 1000)])
        event = next(row for row in self.report("upcoming")["occasions"] if row["name"] == "Eden")
        self.assertEqual(event["spent_cents"], 1200)


class StorageTests(GiftStashCase):
    def assert_invalid(self, data, message="invalid database"):
        self.db.write_text(json.dumps(data), encoding="utf-8")
        self.assertIn(message, self.unchanged("sample", "--force"))

    def test_bad_json_utf8_and_duplicate_keys_are_not_replaced(self):
        for content in (b"", b"\xff", b"{broken", b"null", b'{"version": 1, "version": 1}', b"[" * 2000):
            with self.subTest(content=content[:20]):
                self.db.write_bytes(content)
                self.assertIn("invalid database", self.unchanged("add", "Lee"))
                self.unchanged("sample", "--force")

    def test_schema_version_and_counters(self):
        self.invoke("sample")
        data = self.data()
        for changes in ({"version": 2}, {"version": True}, {"extra": []}, {"history": {}}, {"ideas": None},
                        {"next_idea_id": 3}, {"next_person_id": -1}, {"next_person_id": True}):
            with self.subTest(changes=changes):
                self.assert_invalid({**data, **changes})
        del data["occasions"]
        self.assert_invalid(data)

    def test_exact_model_fields_and_types(self):
        self.invoke("sample")
        data = self.data()
        for section, changes in (("people", {"extra": 1}), ("people", {"archived": 1}), ("ideas", {"paid_cents": 2.1}),
                                 ("ideas", {"status": "bad"}), ("occasions", {"lead": False}),
                                 ("history", {"actual_cents": False}), ("history", {"given_on": None})):
            with self.subTest(section=section, changes=changes):
                rows = [{**data[section][0], **changes}, *data[section][1:]]
                self.assert_invalid({**data, section: rows})
        del data["people"][0]["notes"]
        self.assert_invalid(data, "fields")

    def test_duplicate_records_and_dangling_references(self):
        self.invoke("sample")
        data = self.data()
        for section in ("people", "occasions", "ideas", "history"):
            with self.subTest(section=section):
                self.assert_invalid({**data, section: [*data[section], data[section][0]]}, "duplicate")
        for section, field in (("ideas", "person_id"), ("occasions", "person_id"), ("history", "idea_id")):
            rows = [{**data[section][0], field: 999}, *data[section][1:]]
            self.assert_invalid({**data, section: rows})

    def test_history_and_status_must_agree(self):
        self.invoke("sample")
        data = self.data()
        self.assert_invalid({**data, "history": []}, "disagree")
        self.assert_invalid({**data, "history": [*data["history"], {**data["history"][0], "idea_id": 2}]}, "disagree")
        self.assert_invalid({**data, "history": [*data["history"], {**data["history"][0], "idea_id": 99}]}, "unknown idea")

    def test_invalid_stored_chronology(self):
        self.invoke("sample")
        data = self.data()
        data["ideas"][0].update(bought_on=str(day(-1)), paid_cents=2800)
        self.assert_invalid(data, "before purchase")
        data["history"][0]["given_on"] = str(day(1))
        self.assert_invalid(data, "future")
        data["history"][0]["given_on"] = str(TODAY)
        data["ideas"][2]["bought_on"] = str(day(1))
        self.assert_invalid(data, "future")

    def test_atomic_replacement_failure_cleans_up(self):
        self.invoke("sample")
        for operation in ("fsync", "replace"):
            with self.subTest(operation=operation), patch.object(os, operation, side_effect=OSError("disk error")):
                self.assertIn("disk error", self.unchanged("add", "Lee"))
                self.assertEqual(list(self.base.iterdir()), [self.db])

    def test_write_rechecks_existing_file_and_validates_snapshot(self):
        self.invoke("sample")
        database = load_database(self.db, TODAY)
        original = self.db.read_bytes()
        database.next_idea_id = 1
        with self.assertRaisesRegex(ValueError, "next_idea_id"):
            write_database(self.db, database, TODAY)
        self.assertEqual(self.db.read_bytes(), original)
        self.db.write_text("broken", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "invalid database"):
            write_database(self.db, Database(), TODAY)
        self.assertEqual(self.db.read_bytes(), b"broken")

    def test_symlink_database_and_output_are_rejected(self):
        self.invoke("sample")
        self.copy.symlink_to(self.db)
        before = self.db.read_bytes()
        self.assertIn("symlink", self.invoke("sample", "--force", db=self.copy, status=1))
        self.assertIn("symlink", self.unchanged("export", self.copy, "--force"))
        self.assertTrue(self.copy.is_symlink())
        self.assertEqual(self.db.read_bytes(), before)

    def test_missing_parent_is_a_file_error(self):
        self.invoke("add", "Lee", db=self.base / "missing" / "gifts.json", status=1)
        self.assertEqual(list(self.base.iterdir()), [])


class CsvTests(GiftStashCase):
    def setUp(self):
        super().setUp()
        self.invoke("sample")
        self.invoke("export", self.csv)

    def rows(self):
        with self.csv.open(encoding="utf-8", newline="") as handle:
            return list(csv.DictReader(handle))

    def write_rows(self, rows, header=CSV_FIELDS):
        with self.csv.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=header)
            writer.writeheader()
            writer.writerows(rows)

    def assert_rejected(self, rows):
        self.write_rows(rows)
        error = self.invoke("import", self.csv, db=self.copy, status=1)
        self.assertIn("CSV line", error)
        self.assertFalse(self.copy.exists())
        return error

    def test_round_trip_quoted_unicode_multiline_and_counter_gaps(self):
        note = 'Says "blue, please"\r\n雪\t♥\rnext\n'
        self.invoke("edit", "Maya", "--notes", note, "--birthday", "2000-02-29", "--birthday-budget", 0)
        self.invoke("idea", "Leo", 'Mini, "旅"', "--why", note, "--price", 0, "--detail", "XL")
        self.invoke("status", 4, "wrapped", "--price", "12.39", "--hide", "Desk drawer")
        self.invoke("status", 4, "given", "--price", "13.40", "--occasion", "thank-you")
        self.invoke("archive", "Nora")
        self.invoke("add", "Temporary")
        self.invoke("idea", "Temporary", "Temporary")
        self.invoke("remove", "Temporary", "--yes")
        self.invoke("export-csv", self.csv, "--force")
        self.assertEqual(self.report("import-csv", self.csv, db=self.copy), {"imported": 3})
        self.assertEqual(self.db.read_bytes(), self.copy.read_bytes())
        second = self.base / "again.csv"
        self.invoke("export", second, db=self.copy)
        self.assertEqual(self.csv.read_bytes(), second.read_bytes())
        self.assertEqual(self.report("add", "New", db=self.copy)["person"]["id"], 5)
        self.assertEqual(self.report("idea", "New", "Card", db=self.copy)["idea"]["id"], 6)

    def test_large_notes_round_trip(self):
        self.invoke("edit", "Nora", "--notes", "x" * 150000)
        self.invoke("export", self.csv, "--force")
        previous = csv.field_size_limit()
        self.invoke("import", self.csv, db=self.copy)
        self.assertEqual(csv.field_size_limit(), previous)
        self.assertEqual(self.db.read_bytes(), self.copy.read_bytes())

    def test_utf8_bom_and_reordered_rows_and_columns(self):
        self.write_rows(reversed(self.rows()), tuple(reversed(CSV_FIELDS)))
        self.invoke("import", self.csv, db=self.copy)
        self.assertEqual(self.db.read_bytes(), self.copy.read_bytes())

    def test_empty_collection_round_trip(self):
        self.invoke("export", self.csv, "--force", db=self.copy)
        self.assertFalse(self.copy.exists())
        self.assertEqual(self.invoke("import", self.csv, db=self.copy), "imported 0 people\n")
        self.assertEqual(load_database(self.copy, TODAY), Database())

    def test_export_overwrite_and_database_alias_protection(self):
        original = self.csv.read_bytes()
        self.assertIn("--force", self.unchanged("export", self.csv))
        self.assertEqual(self.csv.read_bytes(), original)
        self.assertIn("over the database", self.unchanged("export", self.db, "--force"))
        os.link(self.db, self.copy)
        self.assertIn("over the database", self.unchanged("export", self.copy, "--force"))

    def test_forced_export_failure_keeps_previous_file(self):
        before = self.csv.read_bytes()
        self.invoke("add", "New")
        with patch.object(os, "replace", side_effect=OSError("disk error")):
            self.unchanged("export", self.csv, "--force")
        self.assertEqual(self.csv.read_bytes(), before)
        self.assertEqual(set(self.base.iterdir()), {self.db, self.csv})

    def test_disjoint_import_appends_without_renumbering(self):
        self.invoke("add", "Kai")
        self.invoke("idea", "Kai", "Socks")
        for name in ("Maya", "Leo", "Nora"):
            self.invoke("remove", name, "--yes")
        self.assertEqual(self.invoke("import", self.csv), "imported 3 people\n")
        self.assertEqual([row["name"] for row in self.report("list")["people"]], ["Maya", "Leo", "Nora", "Kai"])
        self.assertEqual(self.report("idea", "Kai", "Gloves")["idea"]["id"], 5)
        self.assertEqual(self.report("add", "Sam")["person"]["id"], 5)

    def test_collision_with_destination_rejects_whole_batch(self):
        self.assertIn("duplicate", self.unchanged("import", self.csv))
        for name in ("Maya", "Leo", "Nora"):
            self.invoke("remove", name, "--yes")
        self.invoke("add", "MAYA")
        self.assertIn("duplicate person name", self.unchanged("import", self.csv))

    def test_malformed_or_incomplete_csv(self):
        header = ",".join(CSV_FIELDS)
        for content in ("", "type,id\n", header + ",id\n", header + "\nperson,1\n", header + '\n"unterminated'):
            self.csv.write_text(content, encoding="utf-8")
            self.assertIn("CSV line", self.unchanged("import", self.csv))
        self.csv.write_bytes(b"\xff")
        self.unchanged("import", self.csv)

    def test_unknown_type_unused_columns_and_bad_scalar_fields(self):
        rows = self.rows()
        for kind, field, value in (("person", "type", "pet"), ("person", "title", "unused"),
                                   ("person", "archived", "False"), ("person", "budget_cents", "2.50"),
                                   ("occasion", "lead", "-1"), ("occasion", "when", "13-01"),
                                   ("idea", "status", "lost"), ("gift", "actual_cents", ""),
                                   ("gift", "given_on", str(day(1))), ("counters", "next_idea_id", "3")):
            with self.subTest(kind=kind, field=field):
                self.assert_rejected([{**row, field: value} if row["type"] == kind else row for row in rows])

    def test_missing_counters_duplicate_rows_and_orphan_history(self):
        rows = self.rows()
        self.assertIn("missing counters", self.assert_rejected(rows[:-1]))
        for kind in ("person", "occasion", "idea", "gift", "counters"):
            extra = next(row for row in rows if row["type"] == kind)
            self.assertIn("duplicate", self.assert_rejected([*rows, extra]))
        self.assertIn("disagree", self.assert_rejected([row for row in rows if row["type"] != "gift"]))
        self.assertIn("unknown idea", self.assert_rejected([row for row in rows if row["type"] != "idea"]))

    def test_batch_must_be_self_contained(self):
        rows = [row for row in self.rows() if row["type"] in ("occasion", "counters")]
        self.write_rows(rows)
        self.assertIn("unknown person", self.unchanged("import", self.csv))

    def test_late_invalid_row_does_not_write_valid_prefix(self):
        self.invoke("add", "Lee", db=self.copy)
        self.invoke("remove", "Lee", "--yes", db=self.copy)
        before = self.copy.read_bytes()
        rows = self.rows()
        self.write_rows([*rows, {"type": "idea", "id": 100, "title": "bad last row", "person_id": "oops"}])
        self.assertIn("person_id", self.invoke("import", self.csv, db=self.copy, status=1))
        self.assertEqual(self.copy.read_bytes(), before)
