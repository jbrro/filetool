import csv
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from recalldeck.cli import main
from recalldeck.models import Card, Review, parse_date, summary
from recalldeck.srs import parse_grade, schedule
from recalldeck.storage import CSV_FIELDS, Database, load_database, write_database


TODAY = date(2026, 12, 30)
TOMORROW = TODAY + timedelta(days=1)
NEW = Card(1, "Languages", "Thank you", "Merci", TODAY, TODAY)


class SchedulingTests(unittest.TestCase):
    def test_numeric_and_named_grades(self):
        for grade in range(6):
            self.assertEqual(parse_grade(str(grade)), grade)
            self.assertEqual(parse_grade(grade), grade)
        self.assertEqual([parse_grade(name) for name in ("again", "HARD", " Good ", "easy")], [0, 3, 4, 5])

    def test_invalid_grades_never_coerce(self):
        for grade in (True, 3.0, -1, 6, "-1", "pass", "", "03", None):
            with self.subTest(grade=grade), self.assertRaises(ValueError):
                schedule(NEW, grade, TODAY)

    def test_first_pass_is_one_day_and_pure(self):
        reviewed = schedule(NEW, "good", TODAY)
        self.assertEqual(reviewed, replace(NEW, interval=1, due=TOMORROW, last_grade=4, repetitions=1))
        self.assertEqual(reviewed, schedule(NEW, 4, TODAY))
        self.assertEqual(NEW.interval, 0)
        self.assertIsNone(NEW.last_grade)

    def test_consecutive_good_intervals_and_dates(self):
        card = NEW
        for repetition, interval in enumerate((1, 6, 15, 38, 95), 1):
            previous = card.due
            card = schedule(card, 4, previous)
            self.assertEqual((card.repetitions, card.interval, card.ease), (repetition, interval, 2.5))
            self.assertEqual(card.due, previous + timedelta(days=interval))

    def test_growth_uses_old_ease_before_hard_penalty(self):
        card = schedule(schedule(NEW, 4, TODAY), 4, TOMORROW)
        reviewed = schedule(card, "hard", card.due)
        self.assertEqual((reviewed.interval, reviewed.ease, reviewed.repetitions), (15, 2.36, 3))

    def test_all_failing_grades_reset_and_count_lapses(self):
        card = replace(NEW, interval=32, repetitions=5, lapses=1)
        for grade, ease in enumerate((1.7, 1.96, 2.18)):
            with self.subTest(grade=grade):
                failed = schedule(card, grade, TODAY)
                self.assertEqual((failed.interval, failed.due, failed.repetitions), (1, TOMORROW, 0))
                self.assertEqual((failed.lapses, failed.last_grade, failed.ease), (2, grade, ease))

    def test_relearning_starts_the_ladder_over(self):
        card = NEW
        for grade, interval in ((4, 1), (5, 6), (2, 1), (1, 1), (3, 1), (4, 6)):
            card = schedule(card, grade, card.due)
            self.assertEqual(card.interval, interval)
        self.assertEqual((card.repetitions, card.lapses), (2, 2))

    def test_ease_floor_and_recovery(self):
        failed = schedule(schedule(NEW, 0, TODAY), "again", TOMORROW)
        self.assertEqual(failed.ease, 1.3)
        self.assertEqual(schedule(failed, 5, failed.due).ease, 1.4)

    def test_ease_ceiling(self):
        card = NEW
        for _ in range(7):
            card = schedule(card, "easy", card.due)
        self.assertEqual(card.ease, 3.0)

    def test_late_review_uses_actual_day_not_old_due_date(self):
        self.assertEqual(schedule(NEW, "good", date(2028, 2, 28)).due, date(2028, 2, 29))

    def test_invalid_review_dates_and_suspension(self):
        for card, when in ((NEW, date.min), (NEW, date.max), (NEW, "today"), (replace(NEW, suspended=True), TODAY)):
            with self.subTest(when=when), self.assertRaises(ValueError):
                schedule(card, 4, when)


class ValidationTests(unittest.TestCase):
    def test_strict_calendar_dates(self):
        self.assertEqual(parse_date("2024-02-29"), date(2024, 2, 29))
        for value in ("2025-02-29", "20260101", "2026-W01-1", "2026-1-01", " 2026-01-01", None, 1):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_date(value)

    def test_card_text_and_deck(self):
        for changes in ({"front": ""}, {"back": "\t "}, {"deck": " "}, {"deck": "A\nB"}, {"front": 2},
                        {"back": "a\x1bb"}, {"deck": " A"}, {"front": "\ud800"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(NEW, **changes)

    def test_tags_are_distinct_nonempty_labels(self):
        for tags in (("a", "A"), (" ",), (None,), "text", ["a"], (" a",), ("two\nlines",)):
            with self.subTest(tags=tags), self.assertRaises(ValueError):
                replace(NEW, tags=tags)

    def test_card_types_and_ranges(self):
        for changes in ({"id": 0}, {"id": True}, {"interval": -1}, {"repetitions": 1.0}, {"lapses": False},
                        {"last_grade": 6}, {"suspended": 1}, {"due": date.min}, {"created": str(TODAY)}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(NEW, **changes)

    def test_ease_must_be_finite_and_in_range(self):
        for ease in (1.29, 3.01, float("nan"), float("inf"), "2.5", True):
            with self.subTest(ease=ease), self.assertRaises(ValueError):
                replace(NEW, ease=ease)

    def test_review_types_and_ranges(self):
        entry = Review(TODAY, 1, 0, 0, 1)
        for changes in ({"date": None}, {"card_id": 0}, {"grade": True}, {"interval_before": -1},
                        {"interval_after": 0}, {"interval_after": 1.0}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(entry, **changes)


class RecallDeckCase(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(sandbox.cleanup)
        self.base = Path(sandbox.name)
        self.db = self.base / "cards.json"
        self.csv = self.base / "cards.csv"

    def invoke(self, *arguments, status=0, today=TODAY, db=None):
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
            self.assertIn("recalldeck", errors.getvalue())
            self.assertNotIn("Traceback", errors.getvalue())
            return errors.getvalue()
        self.assertEqual(errors.getvalue(), "")
        return output.getvalue()

    def report(self, *arguments, **options):
        return json.loads(self.invoke("--json", *arguments, **options))

    def ids(self, *arguments, **options):
        return [card["id"] for card in self.report(*arguments, **options)["cards"]]

    def data(self):
        return json.loads(self.db.read_text(encoding="utf-8"))

    def assert_unchanged(self, *arguments, status=1, **options):
        before = self.db.read_bytes()
        error = self.invoke(*arguments, status=status, **options)
        self.assertEqual(self.db.read_bytes(), before)
        return error


class CommandTests(RecallDeckCase):
    def test_missing_database_is_empty_and_read_only(self):
        self.assertIn("No matching records", self.invoke("list"))
        self.assertEqual(self.report("due"), {"as_of": str(TODAY), "cards": []})
        self.assertEqual(self.report("decks")["decks"], [])
        self.assertEqual(self.report("stats")["total"]["total"], 0)
        self.assertFalse(self.db.exists())

    def test_default_path_and_local_date(self):
        with patch("recalldeck.cli.date") as clock, redirect_stdout(io.StringIO()):
            clock.today.return_value = TODAY
            original = Path.cwd()
            try:
                os.chdir(self.base)
                self.assertEqual(main(["add", "Thank you", "Merci", "--deck", "Languages"]), 0)
            finally:
                os.chdir(original)
        self.assertEqual(load_database(self.base / "recalldeck.json").get(1), NEW)

    def test_global_flags_after_command_override_earlier_values(self):
        other = self.base / "other.json"
        output = self.invoke("add", "--front", "Salut", "--back", "Hi", "--db", other, "--today", TOMORROW, "--json")
        self.assertEqual(json.loads(output), {"added": 1})
        self.assertFalse(self.db.exists())
        card = self.report("show", 1, db=other)["card"]
        self.assertEqual((card["deck"], card["created"], card["due"]), ("Default", str(TOMORROW), str(TOMORROW)))

    def test_bad_syntax_never_creates_a_database(self):
        for args in ((), ("add",), ("add", "q"), ("add", "q", " "), ("add", "a", "b", "--deck", ""),
                     ("add", "a", "b", "--front", "c"), ("add", "a", "b", "--tags", "a,A"),
                     ("add", "a", "b", "--tags", "a,,b"), ("edit", 1), ("list", "--today", "2027-02-29"),
                     ("delete", 1, "--ye"), ("show", 0), ("show", "two"), ("unknown",)):
            with self.subTest(args=args):
                self.invoke(*args, status=2)
        self.assertFalse(self.db.exists())

    def test_business_and_file_errors_return_one(self):
        for args in (("add", "a", "b", "--due", "2026-01-01"), ("show", 1), ("edit", 9, "--back", "a"),
                     ("import", self.csv), ("add", "a", "b", "--db", self.base / "absent" / "db")):
            with self.subTest(args=args):
                self.invoke(*args, status=1)
        self.assertFalse(self.db.exists())

    def test_edit_preserves_schedule_and_history_and_clears_tags(self):
        self.invoke("sample")
        before = self.report("show", 1)
        self.invoke("edit", 1, "--front", "Kenya", "--back", "Nairobi!", "--deck", "Places", "--tags", "")
        before["card"].update(front="Kenya", back="Nairobi!", deck="Places", tags=[])
        self.assertEqual(self.report("show", 1), before)

    def test_combined_filters_and_case_insensitive_search_on_both_sides(self):
        self.invoke("add", "Rue", "Straße", "--deck", " French ", "--tags", "Places, Travel")
        self.invoke("add", "Rue", "Street", "--deck", "English", "--tag", "Places", "--tag", "Roads")
        self.assertEqual(self.ids("list", "--search", "RUE"), [1, 2])
        self.assertEqual(self.ids("list", "--deck", "french", "--tag", "travel", "--search", "strasse"), [1])
        self.assertEqual(self.ids("due", "--deck", "English", "--tag", "places"), [2])
        self.assertEqual(self.ids("list", "--tag", "place"), [])

    def test_text_prompts_hide_answers_but_show_reveals_them(self):
        self.invoke("add", "two\nlines\t?", "Secret answer")
        for command in ("list", "due"):
            displayed = self.invoke(command)
            self.assertIn("two\\nlines\\t?", displayed)
            self.assertNotIn("Secret answer", displayed)
        self.assertIn("Secret answer", self.invoke("show", 1))

    def test_due_is_inclusive_sorted_by_due_then_numeric_id(self):
        for number in range(1, 11):
            due = TODAY if number in (1, 2, 10) else TOMORROW
            self.invoke("add", str(number), "back", "--due", due)
        self.invoke("add", "older", "back", today="2026-12-28")
        self.assertEqual(self.ids("due"), [11, 1, 2, 10])
        self.assertEqual(self.ids("list", "--due"), [1, 2, 10, 11])
        self.assertEqual(self.ids("due", today="2026-12-29"), [11])
        self.assertEqual(len(self.ids("due", today=TOMORROW)), 11)

    def test_suspend_and_resume_do_not_move_due_or_erase_history(self):
        self.invoke("sample")
        before = self.report("show", 1)
        self.invoke("suspend", 1)
        self.assertEqual(self.ids("list"), [1, 2, 3, 4, 5])
        self.assertEqual(self.ids("list", "--suspended"), [1, 5])
        self.assertEqual(self.ids("list", "--active"), [2, 3, 4])
        self.assertEqual(self.ids("due"), [2, 3])
        self.invoke("resume", 1)
        self.assertEqual(self.report("show", 1), before)
        self.assertEqual(self.ids("due"), [1, 2, 3])

    def test_delete_is_guarded_and_removes_only_matching_history(self):
        self.invoke("sample")
        self.assert_unchanged("delete", 1, status=2)
        self.assert_unchanged("delete", 1, "--confirm-id", 2)
        self.invoke("delete", 1, "--confirm-id", 1)
        self.assertEqual([entry["card_id"] for entry in self.data()["history"]], [4] * 4)
        self.invoke("delete", 5, "--yes")
        self.assertEqual(self.report("add", "next", "answer"), {"added": 6})

    def test_decks_are_sorted_and_count_paused_cards_separately(self):
        self.invoke("sample")
        self.assertEqual(self.report("decks")["decks"], [
            {"deck": "Geography", "total": 3, "active": 2, "suspended": 1},
            {"deck": "Science", "total": 2, "active": 2, "suspended": 0},
        ])
        self.assertIn("Geography", self.invoke("decks"))


class ReviewTests(RecallDeckCase):
    def setUp(self):
        super().setUp()
        self.grades = self.base / "grades.txt"
        self.invoke("add", "one", "back")
        self.invoke("add", "two", "back")

    def test_batch_records_grades_and_prints_next_due_dates(self):
        result = self.invoke("review", "--grades", "2:easy,1:2")
        self.assertIn("NEXT DUE", result)
        self.assertEqual(result.count(str(TOMORROW)), 2)
        self.assertEqual(self.data()["history"], [Review(TODAY, 2, 5, 0, 1).record(), Review(TODAY, 1, 2, 0, 1).record()])
        self.assertEqual(self.ids("due"), [])
        self.assertEqual(self.ids("due", today=TOMORROW), [1, 2])

    def test_file_accepts_bom_blank_lines_and_commas(self):
        self.grades.write_text("\ufeff1: good , 2:3\n\n", encoding="utf-8")
        result = self.report("review", "--grades-file", self.grades)
        self.assertEqual([entry["grade"] for entry in result["reviews"]], [4, 3])
        self.grades.write_text("2:again\n1:easy\n", encoding="utf-8")
        self.invoke("review", "--grades-file", self.grades, today=TOMORROW)
        self.assertEqual([card["interval"] for card in self.data()["cards"]], [6, 1])

    def test_mixed_sources_dry_run_matches_commit_without_writing(self):
        self.grades.write_text("2:again\n", encoding="utf-8")
        args = ("review", "--grades", "1:good", "--grades-file", self.grades)
        before = self.db.read_bytes()
        with patch("recalldeck.cli.write_database") as writer:
            preview = self.report(*args, "--dry-run")
            self.assertIn("Dry run", self.invoke(*args, "--dry-run"))
            writer.assert_not_called()
        self.assertEqual(self.db.read_bytes(), before)
        self.assertTrue(preview["dry_run"])
        self.assertEqual(self.report(*args), {**preview, "dry_run": False})
        self.assertEqual(len(self.data()["history"]), 2)

    def test_rejects_duplicate_in_batch_and_across_sources(self):
        self.grades.write_text("1:4", encoding="utf-8")
        self.assert_unchanged("review", "--grades", "1:0,1:5")
        self.assert_unchanged("review", "--grades", "1:3", "--grades-file", self.grades)
        self.assert_unchanged("review", "--grades", "1:4", "--grades", "1:4", "--dry-run")

    def test_late_unknown_or_suspended_id_rejects_whole_batch(self):
        self.assert_unchanged("review", "--grades", "1:4,99:good")
        self.invoke("suspend", 2)
        self.assertIn("suspended", self.assert_unchanged("review", "--grades", "1:4,2:5"))

    def test_invalid_inline_pairs_are_syntax_errors(self):
        self.assert_unchanged("review", status=2)
        for pairs in ("", "1", "0:2", "1:6", "1:easy,", "1:2:3", "1:good,2:maybe", "9.5:0"):
            with self.subTest(pairs=pairs):
                self.assert_unchanged("review", "--grades", pairs, status=2)

    def test_missing_and_malformed_grade_files_abort(self):
        args = ("review", "--grades", "1:good", "--grades-file", self.grades)
        self.assert_unchanged(*args)
        for bad in (b"\n", b"2:3\n3:9", b"2:\xff"):
            self.grades.write_bytes(bad)
            self.assert_unchanged(*args)

    def test_same_day_repeats_are_distinct_but_backdating_is_rejected(self):
        self.invoke("review", "--grades", "1:4", today=TOMORROW)
        self.invoke("review", "--grades", "1:3", today=TOMORROW)
        self.assertEqual(self.data()["history"][-1], Review(TOMORROW, 1, 3, 1, 6).record())
        self.assert_unchanged("review", "--grades", "2:4,1:4")
        self.assert_unchanged("review", "--grades", "2:4", today="2026-12-29")

    def test_calendar_overflow_does_not_write(self):
        self.assertIn("calendar", self.assert_unchanged("review", "--grades", "2:4", today=date.max))


class StatsTests(RecallDeckCase):
    def test_ungraded_is_not_zero_retention(self):
        self.invoke("add", "a", "b")
        total = self.report("stats")["total"]
        self.assertEqual((total["reviews"], total["passed"], total["retention_pct"]), (0, 0, None))
        self.assertNotIn("0.00%", self.invoke("stats"))

    def test_counts_split_today_overdue_and_suspended(self):
        self.invoke("sample")
        result = self.report("stats")
        total = result["total"]
        self.assertEqual((total["total"], total["due_today"], total["overdue"], total["suspended"]), (5, 2, 1, 1))
        self.assertEqual((total["new"], total["mature"]), (3, 1))
        self.assertEqual([(row["deck"], row["overdue"], row["due_today"]) for row in result["decks"]],
                         [("Geography", 1, 1), ("Science", 0, 1)])

    def test_retention_weights_every_grade_not_card_or_deck_averages(self):
        self.invoke("sample")
        self.invoke("review", "--grades", "1:3,2:again,3:easy")
        result = self.report("stats")
        self.assertEqual([row["retention_pct"] for row in result["decks"]], [66.67, 100.0])
        total = result["total"]
        self.assertEqual((total["passed"], total["reviews"], total["retention_pct"]), (7, 8, 87.5))
        self.assertEqual(total["new"], 1)
        self.assertIn("87.50% (7/8)", self.invoke("stats"))

    def test_moving_and_pausing_keep_reviews_but_cutoff_excludes_future_grades(self):
        self.invoke("add", "a", "b")
        self.invoke("review", "--grades", "1:1")
        self.invoke("review", "--grades", "1:5", today=TOMORROW)
        self.invoke("edit", 1, "--deck", "Moved")
        self.invoke("suspend", 1)
        deck = self.report("stats")["decks"][0]
        self.assertEqual((deck["deck"], deck["reviews"], deck["retention_pct"], deck["forecast_7d"]), ("Moved", 1, 0, 0))
        self.assertEqual(self.report("stats", today=TOMORROW)["total"]["retention_pct"], 50.0)

    def test_forecast_boundaries_and_daily_counts(self):
        for offset in (0, 1, 1, 7, 8, 14, 15):
            self.invoke("add", "front", "back", "--due", TODAY + timedelta(days=offset))
        self.invoke("suspend", 3)
        result = self.report("stats")
        for row in (result["total"], result["decks"][0]):
            self.assertEqual((row["forecast_7d"], row["forecast_14d"]), (2, 4))
            self.assertEqual(row["forecast"], {
                str(TODAY + timedelta(days=offset)): int(offset in (1, 7, 8, 14)) for offset in range(1, 15)
            })

    def test_maturity_boundary_is_inclusive(self):
        cards = [replace(NEW, id=number, interval=interval) for number, interval in enumerate((20, 21, 22), 1)]
        self.assertEqual(summary(cards, [], TODAY)["mature"], 2)

    def test_forecast_at_calendar_end(self):
        self.assertEqual(self.report("stats", today=date.max)["total"]["forecast"], {})


class StorageTests(RecallDeckCase):
    def test_atomic_write_uses_same_directory_and_flushes(self):
        with patch("recalldeck.storage.os.replace", wraps=os.replace) as rename, \
                patch("recalldeck.storage.os.fsync", wraps=os.fsync) as sync:
            self.invoke("add", "a", "b")
        sync.assert_called_once()
        rename.assert_called_once()
        temporary, destination = rename.call_args.args
        self.assertEqual((temporary.parent, destination), (self.base, self.db))
        self.assertEqual(list(self.base.iterdir()), [self.db])
        self.assertEqual(self.data()["version"], 1)

    def test_failed_replace_preserves_original_and_cleans_up(self):
        self.invoke("sample")
        with patch("recalldeck.storage.os.replace", side_effect=OSError("cannot replace")):
            self.assert_unchanged("review", "--grades", "1:good")
        self.assertEqual(list(self.base.iterdir()), [self.db])

    def test_failed_fsync_leaves_no_partial_file(self):
        with patch("recalldeck.storage.os.fsync", side_effect=OSError("disk full")):
            self.assertIn("disk full", self.invoke("sample", status=1))
        self.assertEqual(list(self.base.iterdir()), [])

    def test_direct_write_checks_destination_and_proposed_snapshot(self):
        self.db.write_bytes(b"broken")
        with self.assertRaises(ValueError):
            write_database(self.db, Database())
        self.assertEqual(self.db.read_bytes(), b"broken")
        other = self.base / "new.json"
        with self.assertRaises(ValueError):
            write_database(other, Database(cards={1: NEW}, next_id=1))
        self.assertFalse(other.exists())

    def test_corrupt_json_cannot_be_replaced_even_with_force(self):
        for data in (b"", b"{", b"\xff", b"[]", b"[" * 1500 + b"]" * 1500,
                     b'{"version":1,"version":1,"cards":[],"history":[],"next_id":1}'):
            with self.subTest(data=data[:30]):
                self.db.write_bytes(data)
                self.assertIn("invalid database", self.assert_unchanged("sample", "--force"))
                self.assert_unchanged("add", "a", "b")

    def test_rejects_bad_envelopes_counters_and_duplicate_cards(self):
        self.invoke("sample")
        good = self.data()
        for changes in ({"version": 2}, {"version": True}, {"extra": None}, {"cards": {}}, {"history": None},
                        {"next_id": 5}, {"next_id": True}, {"cards": good["cards"] * 2}):
            with self.subTest(changes=changes):
                self.db.write_text(json.dumps({**good, **changes}), encoding="utf-8")
                self.assert_unchanged("sample", "--force")

    def test_bad_card_shapes_types_or_schedule_block_writes(self):
        self.invoke("sample")
        good = self.data()
        card = good["cards"][0]
        for bad in (None, {}, dict(card, extra=""), dict(card, ease=float("nan")), dict(card, tags="a"),
                    dict(card, due="2026-12-31"), dict(card, last_grade=3), dict(card, repetitions=2),
                    dict(card, suspended=1), dict(card, interval=True), dict(card, created="2026-11-31")):
            with self.subTest(bad=bad):
                good["cards"][0] = bad
                self.db.write_text(json.dumps(good), encoding="utf-8")
                self.assert_unchanged("suspend", 2)

    def test_missing_or_inconsistent_history_blocks_writes(self):
        self.invoke("sample")
        good = self.data()
        first, *rest = good["history"]
        for bad in (None, {}, dict(first, card_id=99), dict(first, grade=7), dict(first, interval_before=1),
                    dict(first, interval_after=2), dict(first, date="2026-12-30")):
            with self.subTest(bad=bad):
                good["history"] = [bad, *rest] if bad is not None else rest
                self.db.write_text(json.dumps(good), encoding="utf-8")
                self.assert_unchanged("sample", "--force")

    def test_database_and_output_symlinks_are_refused(self):
        self.invoke("sample")
        link = self.base / "link"
        link.symlink_to(self.db)
        self.assert_unchanged("sample", link, "--force")
        self.csv.symlink_to(self.base / "missing")
        self.invoke("export", self.csv, "--force", status=1)
        self.assertTrue(self.csv.is_symlink())
        self.assertFalse(self.csv.exists())

    def test_sample_is_fixed_and_replacement_requires_force(self):
        self.invoke("sample")
        before = self.db.read_bytes()
        self.invoke("add", "a", "b")
        self.assert_unchanged("sample")
        self.invoke("sample", "--force", today=date.min)
        self.assertEqual(self.db.read_bytes(), before)

    def test_sample_path_overrides_default_and_checks_that_destination(self):
        other = self.base / "example.json"
        self.invoke("sample", other)
        self.assertFalse(self.db.exists())
        self.assertEqual(len(load_database(other).cards), 5)
        other.write_bytes(b"{}")
        self.invoke("sample", other, "--force", status=1)
        self.assertEqual(other.read_bytes(), b"{}")


class CsvTests(RecallDeckCase):
    def write_rows(self, *rows, header=CSV_FIELDS):
        with self.csv.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=header)
            writer.writeheader()
            writer.writerows(rows)

    def card_row(self, **changes):
        return {"type": "card", **NEW.record(), "id": 2, "tags": "[]", "suspended": "false", **changes}

    def round_trip(self):
        restored = self.base / "restored.json"
        exported = self.base / "again.csv"
        self.invoke("export", self.csv)
        self.invoke("import-csv", self.csv, db=restored)
        self.invoke("export-csv", exported, db=restored)
        self.assertEqual(exported.read_bytes(), self.csv.read_bytes())
        self.assertEqual(restored.read_bytes(), self.db.read_bytes())

    def test_round_trip_retains_all_fields_multiline_text_and_history(self):
        self.invoke("sample")
        self.invoke("add", 'Café, "chaud"\r\n🌿', "  back\twith\nspaces  ", "--deck", "Écrire, lire",
                    "--tag", "one,two", "--tag", '"quotes"')
        self.invoke("review", "--grades", "6:0,1:4,3:easy")
        self.invoke("suspend", 6)
        self.round_trip()
        with self.csv.open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(json.loads(rows[5]["tags"]), ["one,two", '"quotes"'])
        self.assertEqual((rows[5]["suspended"], rows[5]["last_grade"], rows[5]["lapses"]), ("true", "0", "1"))
        self.assertEqual((rows[-1]["type"], rows[-1]["id"]), ("review", "3"))

    def test_round_trip_after_deleting_last_card_keeps_counter(self):
        self.invoke("add", "a", "b")
        self.invoke("delete", 1, "--yes")
        self.round_trip()
        self.assertIn("next_id,2,", self.csv.read_text(encoding="utf-8"))

    def test_large_face_round_trip_restores_csv_field_limit(self):
        previous = csv.field_size_limit()
        self.invoke("add", "q", "a" * 150000)
        self.round_trip()
        self.assertEqual(csv.field_size_limit(), previous)

    def test_append_bom_reordered_header_and_noncontiguous_ids(self):
        self.invoke("add", "first", "one")
        self.write_rows(self.card_row(id=13), self.card_row(), header=tuple(reversed(CSV_FIELDS)))
        self.assertEqual(self.report("import", self.csv), {"imported": 2})
        self.assertEqual(self.ids("list"), [1, 2, 13])
        self.assertEqual(self.report("add", "another", "one"), {"added": 14})

    def test_duplicate_id_in_file_or_destination_rejects_whole_batch(self):
        self.invoke("add", "original", "answer")
        for conflict in (1, 2):
            self.write_rows(self.card_row(), self.card_row(id=conflict, front="new"))
            self.assertIn("duplicate card id", self.assert_unchanged("import", self.csv))

    def test_invalid_last_card_rejects_whole_batch(self):
        self.invoke("add", "original", "answer")
        for changes in ({"deck": " "}, {"back": ""}, {"tags": "null"}, {"tags": '["a", "A"]'},
                        {"ease": "nan"}, {"ease": "1.2"}, {"due": "2026-02-29"}, {"interval": "1.0"},
                        {"suspended": "0"}, {"last_grade": "0"}, {"date": str(TODAY)}):
            with self.subTest(changes=changes):
                self.write_rows(self.card_row(), self.card_row(id=3, **changes))
                self.assert_unchanged("import", self.csv)

    def test_rejects_orphan_reviews_and_mismatched_intervals(self):
        self.invoke("add", "original", "answer")
        card = self.card_row(due=TOMORROW, interval=1, repetitions=1, last_grade=4)
        entry = {"type": "review", "id": 2, "date": TODAY, "grade": 4, "interval_before": 0, "interval_after": 1}
        for rows in ((entry, card), (card,), (card, dict(entry, id=1)), (card, dict(entry, grade=6)),
                     (card, dict(entry, front="extra")), (card, dict(entry, interval_after=2))):
            with self.subTest(rows=rows):
                self.write_rows(*rows)
                self.assert_unchanged("import", self.csv)

    def test_invalid_counter_or_record_type_rejects_import(self):
        counter = {"type": "next_id", "id": 7}
        for rows in ((counter, counter), (dict(counter, id=2),), (dict(counter, back="x"),), ({"type": "other", "id": 5},)):
            with self.subTest(rows=rows):
                self.write_rows(self.card_row(), *rows)
                self.invoke("import", self.csv, status=1)
                self.assertFalse(self.db.exists())

    def test_invalid_encoding_header_width_and_quoting_are_file_errors(self):
        header = (",".join(CSV_FIELDS) + "\n").encode()
        for content in (b"", b"\xff", b"id,front,back\n", header.replace(b"front", b"back"),
                        header + b"card,1\n", header + b'card,1,"broken\n'):
            with self.subTest(content=content):
                self.csv.write_bytes(content)
                self.invoke("import", self.csv, status=1)
                self.assertFalse(self.db.exists())

    def test_export_guard_and_failed_replacement_preserve_previous_csv(self):
        self.invoke("sample")
        self.csv.write_bytes(b"previous")
        self.invoke("export", self.csv, status=1)
        with patch("recalldeck.storage.os.replace", side_effect=OSError("cannot replace")):
            self.invoke("export", self.csv, "--force", status=1)
        self.assertEqual(self.csv.read_bytes(), b"previous")
        self.assertEqual(set(self.base.iterdir()), {self.csv, self.db})
        self.invoke("export", self.csv, "--force")
        self.assertTrue(self.csv.read_bytes().startswith(b"type,id,"))

    def test_export_cannot_overwrite_own_database_or_hard_link(self):
        self.invoke("sample")
        self.csv.hardlink_to(self.db)
        for target in (self.db, self.csv):
            self.assertIn("database", self.assert_unchanged("export", target, "--force"))

    def test_corrupt_database_blocks_valid_import_and_forced_export(self):
        self.write_rows(self.card_row())
        before = self.csv.read_bytes()
        self.db.write_bytes(b"not JSON")
        self.assert_unchanged("import", self.csv)
        self.assert_unchanged("export", self.csv, "--force")
        self.assertEqual(self.csv.read_bytes(), before)
