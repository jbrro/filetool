import csv
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from streakline.cli import main
from streakline.models import Checkin, Habit, parse_date, parse_schedule
from streakline.reports import Timeline, today_view
from streakline.storage import CSV_FIELDS, load_database


MONDAY = date(2026, 12, 28)
TODAY = date(2026, 12, 29)


def offset(days):
    return MONDAY + timedelta(days=days)


def checked(days, count=1):
    return Checkin(offset(days), count)


def skipped(days):
    return Checkin(offset(days), 0, skipped=True)


def score(*entries, start=0, through=7, schedule="daily", target=None):
    habit = Habit(1, "Read", offset(start), None if target else schedule, target, checkins=entries)
    return Timeline(habit, offset(through)).stats()


def streaks(row):
    return row["current_streak"], row["longest_streak"]


class ScheduleTests(unittest.TestCase):
    def test_builtins_are_case_insensitive(self):
        for name in ("daily", "weekdays", "weekends"):
            self.assertEqual(parse_schedule(f" {name.upper()} "), name)

    def test_lists_are_sorted_in_week_order(self):
        self.assertEqual(parse_schedule("FRI, mon,Wed"), "mon,wed,fri")
        self.assertEqual(parse_schedule(" Sun "), "sun")

    def test_lists_matching_builtins_use_canonical_name(self):
        self.assertEqual(parse_schedule("sun,sat"), "weekends")
        self.assertEqual(parse_schedule("fri,thu,wed,tue,mon"), "weekdays")
        self.assertEqual(parse_schedule("mon,tue,wed,thu,fri,sat,sun"), "daily")

    def test_rejects_unknown_repeated_and_empty_days(self):
        for value in ("", "Monday", "m", "mon,", "mon,MON", "tue,,fri", "weekends,wed", "tue;wed", None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_schedule(value)

    def test_only_calendar_dates_in_extended_form(self):
        self.assertEqual(parse_date("2024-02-29"), date(2024, 2, 29))
        for value in ("2025-02-29", "2026-1-05", "20261229", "2026-W53-1", "2026-12-29T00:00", 1):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_date(value)


class StreakTests(unittest.TestCase):
    def test_today_pending_extends_deadline_not_streak(self):
        row = score(checked(0), checked(1), through=2)
        self.assertEqual(streaks(row), (2, 2))
        self.assertEqual(row["completion"]["all"], {"completed": 2, "opportunities": 2, "rate_pct": 100.0})

    def test_today_checked_counts_immediately_and_only_once(self):
        self.assertEqual(streaks(score(checked(0, 100), checked(1, 4), through=1)), (2, 2))

    def test_missed_yesterday_resets_current_but_not_longest(self):
        self.assertEqual(streaks(score(checked(0), checked(1), through=3)), (0, 2))

    def test_out_of_order_backfill_rejoins_runs(self):
        entries = (checked(3), checked(0), checked(1))
        self.assertEqual(streaks(score(*entries, through=3)), (1, 2))
        self.assertEqual(streaks(score(*entries, checked(2), through=3)), (4, 4))

    def test_skips_bridge_runs_but_do_not_inflate_rate_or_length(self):
        row = score(checked(0), skipped(1), skipped(2), checked(3), skipped(5), through=5)
        self.assertEqual(streaks(row), (0, 2))
        self.assertEqual(row["completion"]["all"], {"completed": 2, "opportunities": 3, "rate_pct": 66.67})

    def test_trailing_skips_preserve_the_current_streak(self):
        self.assertEqual(streaks(score(checked(0), skipped(1), skipped(2), through=2)), (1, 1))

    def test_weekdays_bridge_unchecked_weekends(self):
        row = score(checked(4), checked(7), start=4, schedule="weekdays")
        self.assertEqual(streaks(row), (2, 2))
        self.assertEqual(row["completion"]["7d"]["opportunities"], 2)

    def test_weekend_streak_survives_five_off_days(self):
        row = score(checked(5), checked(6), through=12, schedule="weekends")
        self.assertEqual(streaks(row), (2, 2))

    def test_custom_schedule_excludes_bonus_checks_and_counts_real_misses(self):
        row = score(checked(0), checked(1), checked(4), checked(7), schedule="mon,wed,fri")
        self.assertEqual(streaks(row), (2, 2))
        self.assertEqual(row["completion"]["all"]["rate_pct"], 75.0)

    def test_no_opportunities_is_distinct_from_zero_percent(self):
        for row in (score(start=8), score(through=0), score(skipped(0), through=1)):
            self.assertEqual(streaks(row), (0, 0))
            self.assertIsNone(row["completion"]["all"]["rate_pct"])
        self.assertEqual(score(through=1)["completion"]["all"]["rate_pct"], 0)

    def test_windows_include_today_and_drop_exact_cutoffs(self):
        row = score(*(checked(-age) for age in (0, 6, 7, 29, 30, 89, 90)), start=-99, through=0)
        for key, completed, total in (("7d", 2, 7), ("30d", 4, 30), ("90d", 6, 90), ("all", 7, 100)):
            with self.subTest(key=key):
                self.assertEqual(row["completion"][key], {
                    "completed": completed, "opportunities": total, "rate_pct": round(completed * 100 / total, 2),
                })

    def test_leap_day_is_a_scheduled_day(self):
        habit = Habit(1, "Walk", date(2024, 2, 28), checkins=(Checkin(date(2024, 2, 28)), Checkin(date(2024, 3, 1))))
        self.assertEqual(streaks(Timeline(habit, date(2024, 3, 1)).stats()), (1, 1))

    def test_reports_do_not_score_later_entries(self):
        self.assertEqual(streaks(score(checked(0), checked(2), checked(3), through=1)), (1, 1))
        self.assertEqual(streaks(score(checked(0), checked(2, 2), through=1, target=3)), (0, 0))

    def test_weekly_sums_counts_across_iso_year_boundary(self):
        row = score(checked(0), checked(4, 2), checked(7, 5), target=3)
        self.assertEqual(row["streak_unit"], "weeks")
        self.assertEqual(streaks(row), (2, 2))
        self.assertEqual(row["completion"]["all"]["completed"], 2)

    def test_weekly_excess_does_not_roll_over(self):
        row = score(checked(6, 10), checked(7), target=3, through=14)
        self.assertEqual(streaks(row), (0, 1))
        self.assertEqual(row["completion"]["all"]["rate_pct"], 50.0)

    def test_current_week_pending_through_sunday(self):
        row = score(checked(0, 2), checked(13), target=2, through=13)
        self.assertEqual(streaks(row), (1, 1))
        self.assertEqual(row["completion"]["all"]["opportunities"], 1)
        self.assertEqual(streaks(score(checked(0, 2), checked(13), target=2, through=14)), (0, 1))

    def test_weekly_skip_excuses_a_short_week_without_awarding_it(self):
        row = score(checked(2, 3), skipped(9), checked(10), checked(14, 3), target=3, through=14)
        self.assertEqual(streaks(row), (2, 2))
        self.assertEqual(row["completion"]["all"]["opportunities"], 2)

    def test_weekly_target_wins_over_skip_in_same_week(self):
        row = score(skipped(0), checked(6, 2), target=2)
        self.assertEqual(streaks(row), (1, 1))

    def test_weekly_window_scores_on_sunday_or_today_for_open_goal_met(self):
        row = score(checked(5, 2), checked(15, 2), target=2, through=15, start=5)
        self.assertEqual(row["completion"]["7d"], {"completed": 1, "opportunities": 2, "rate_pct": 50.0})
        self.assertEqual(row["completion"]["30d"]["rate_pct"], 66.67)

    def test_calendar_edges_never_require_year_zero_or_10000(self):
        for day in (date.min, date.max):
            habit = Habit(1, "Read", day, None, 2, checkins=(Checkin(day, 2),))
            timeline = Timeline(habit, day)
            self.assertEqual(streaks(timeline.stats()), (1, 1))
            self.assertEqual(timeline.heatmap(2)[-1]["count"], 2)
            self.assertEqual(today_view([habit], day)["missed"], [])


class StreakLineCase(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(sandbox.cleanup)
        self.base = Path(sandbox.name)
        self.db = self.base / "habits.json"
        self.csv = self.base / "habits.csv"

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
            self.assertIn("streakline", errors.getvalue())
            self.assertNotIn("Traceback", errors.getvalue())
            return errors.getvalue()
        self.assertEqual(errors.getvalue(), "")
        return output.getvalue()

    def report(self, *arguments, **options):
        return json.loads(self.invoke("--json", *arguments, **options))

    def habit(self, reference=1):
        return self.report("show", reference)["habit"]

    def data(self):
        return json.loads(self.db.read_text(encoding="utf-8"))


class CommandTests(StreakLineCase):
    def test_missing_database_reads_empty_without_creating_file(self):
        self.assertIn("No matching records", self.invoke("list"))
        self.assertEqual(self.report("stats"), {"as_of": str(TODAY), "habits": []})
        self.assertEqual(self.report("today"), {"as_of": str(TODAY), "due": [], "done": [], "skipped": [], "missed": []})
        self.assertFalse(self.db.exists())

    def test_default_database_and_local_clock(self):
        with patch("streakline.cli.date") as clock, redirect_stdout(io.StringIO()):
            clock.today.return_value = MONDAY
            original = Path.cwd()
            try:
                os.chdir(self.base)
                self.assertEqual(main(["add", "  Read  "]), 0)
            finally:
                os.chdir(original)
        self.assertEqual(load_database(self.base / "streakline.json").get("read"), Habit(1, "Read", MONDAY))

    def test_global_flags_work_after_command_and_override_earlier_values(self):
        other = self.base / "custom.json"
        output = self.invoke("add", "Café", "--db", other, "--today", MONDAY, "--json", "--notes", "warm")
        self.assertEqual(json.loads(output), {"added": 1})
        self.assertFalse(self.db.exists())
        self.assertEqual(self.report("show", "CAFÉ", db=other)["habit"]["started"], str(MONDAY))

    def test_invalid_arguments_are_usage_errors_before_writing(self):
        for args in (("add", " "), ("add", "Read", "--target-per-week", 0),
                     ("add", "Read", "--target-per-week", 2, "--schedule", "daily"),
                     ("add", "Read", "--schedule", "mon,mon"), ("add", "Read", "--started", "2025-02-29"),
                     ("edit", 1), ("check", 1, "--count", -1), ("check", 1, "--count", "1.5"),
                     ("check", 1, "20261229"), ("heatmap", 1, "--weeks", 0), ("list", "--today", "today")):
            with self.subTest(args=args):
                self.invoke(*args, status=2)
        self.assertFalse(self.db.exists())

    def test_rename_by_name_and_edit_preserve_history(self):
        self.invoke("add", "Go out", "--notes", "morning")
        self.invoke("check", "GO OUT", "--note", "sunny")
        self.invoke("rename", "Go out", "Walk")
        self.invoke("edit", 1, "--started", MONDAY, "--notes", "", "--schedule", "fri,tue")
        row = self.habit("walk")
        self.assertEqual((row["name"], row["notes"], row["schedule"], row["started"]), ("Walk", "", "tue,fri", str(MONDAY)))
        self.assertEqual(row["checkins"][0]["note"], "sunny")
        self.invoke("show", "Go out", status=1)

    def test_edit_switches_schedule_modes_and_rescores(self):
        self.invoke("add", "Read", "--schedule", "weekends")
        self.invoke("check", 1, "--count", 3)
        self.assertEqual(streaks(self.habit()), (0, 0))
        self.invoke("edit", 1, "--target-per-week", 3, "--name", "Chapters")
        weekly = self.habit()
        self.assertEqual((weekly["schedule"], weekly["target_per_week"], weekly["current_streak"]), (None, 3, 1))
        self.invoke("edit", 1, "--schedule", "weekdays")
        self.assertIsNone(self.habit()["target_per_week"])

    def test_duplicate_names_rejected_casefolded_even_if_archived(self):
        self.invoke("add", "Straße")
        self.invoke("archive", 1)
        self.invoke("add", "Other")
        before = self.db.read_bytes()
        for args in (("add", " STRASSE "), ("rename", 2, "Straße"), ("edit", 2, "--name", "strasse")):
            self.assertIn("duplicate habit name", self.invoke(*args, status=1))
        self.assertEqual(self.db.read_bytes(), before)

    def test_archive_filters_active_reports_but_retains_history(self):
        self.invoke("add", "Walk")
        self.invoke("check", 1)
        self.assertEqual(self.report("archive", 1), {"archived": 1})
        for command in ("list", "stats"):
            self.assertEqual(self.report(command)["habits"], [])
            self.assertTrue(self.report(command, "--all")["habits"][0]["archived"])
        self.assertEqual(self.report("today")["done"], [])
        self.assertEqual(len(self.report("history")["history"]), 1)
        self.assertEqual(self.report("stats", 1)["habits"][0]["current_streak"], 1)
        for command in ("check", "uncheck", "skip"):
            self.assertIn("unarchive", self.invoke(command, 1, status=1))
        self.invoke("unarchive", 1)
        self.assertFalse(self.habit()["archived"])
        self.assertEqual(self.report("today")["done"], [{"id": 1, "name": "Walk"}])

    def test_delete_requires_confirmation_and_never_reuses_id(self):
        self.invoke("add", "Read")
        self.invoke("check", 1)
        before = self.db.read_bytes()
        self.invoke("delete", 1, status=2)
        self.assertEqual(self.db.read_bytes(), before)
        self.invoke("delete", 1, "--yes")
        self.assertEqual(self.report("history")["history"], [])
        self.assertEqual(self.report("add", "Read"), {"added": 2})

    def test_cannot_move_start_past_a_record(self):
        self.invoke("add", "Read", "--started", MONDAY)
        self.invoke("skip", 1, MONDAY)
        before = self.db.read_bytes()
        self.assertIn("before the start", self.invoke("edit", 1, "--started", TODAY, status=1))
        self.assertEqual(self.db.read_bytes(), before)

    def test_future_start_not_due_and_rejects_early_or_future_logs(self):
        self.invoke("add", "Read", "--started", offset(2))
        self.assertEqual(self.report("today")["due"], [])
        for command in ("check", "skip"):
            self.assertIn("before the start", self.invoke(command, 1, status=1))
            self.assertIn("future", self.invoke(command, 1, offset(2), status=1))
        self.assertEqual(self.habit()["checkins"], [])

    def test_check_and_skip_never_overwrite_an_entry(self):
        self.invoke("add", "Read")
        self.invoke("check", 1, "--count", 4, "--note", "keep this")
        before = self.db.read_bytes()
        for command in ("check", "skip"):
            self.assertIn("uncheck first", self.invoke(command, 1, status=1))
        self.assertEqual(self.db.read_bytes(), before)
        self.invoke("uncheck", 1)
        self.invoke("skip", 1, "--note", "rest")
        self.invoke("check", 1, status=1)
        self.assertEqual(self.habit()["checkins"], [{"date": str(TODAY), "count": 0, "note": "rest", "skipped": True}])
        self.invoke("uncheck", 1)
        self.assertIn("no check or skip", self.invoke("uncheck", 1, status=1))

    def test_history_orders_by_date_then_id_and_obeys_cutoff_and_filter(self):
        self.invoke("add", "Read", "--started", MONDAY)
        self.invoke("add", "Walk")
        self.invoke("check", 2)
        self.invoke("check", 1, "--count", 2, "--note", "a\nb")
        self.invoke("skip", 1, MONDAY)
        rows = self.report("history")["history"]
        self.assertEqual([(row["id"], row["count"]) for row in rows], [(1, 2), (2, 1), (1, 0)])
        self.assertEqual(self.report("history", "Walk")["history"], [rows[1]])
        self.assertEqual(self.report("history", today=MONDAY)["history"], [rows[2]])
        self.assertIn("a\\nb", self.invoke("history"))

    def test_today_groups_active_habits_and_last_scheduled_miss(self):
        self.invoke("sample")
        self.invoke("skip", 1)
        self.invoke("add", "Laundry", "--schedule", "fri", "--started", offset(-7))
        view = self.report("today")
        self.assertEqual(view["skipped"], [{"id": 1, "name": "Walk"}])
        self.assertEqual(view["done"], [{"id": 3, "name": "Stretch"}])
        self.assertEqual(view["due"], [{"id": 2, "name": "Read chapters", "week_count": 2, "target_per_week": 3}])
        self.assertEqual([(row["id"], row["date"]) for row in view["missed"]], [(3, str(MONDAY)), (5, str(offset(-3)))])

    def test_weekly_reminders_report_previous_sunday_and_progress(self):
        self.invoke("add", "Read", "--target-per-week", 3, "--started", offset(-7))
        self.invoke("check", 1, offset(-1))
        self.invoke("check", 1, MONDAY, "--count", 3)
        view = self.report("today")
        self.assertEqual(view["due"], [])
        self.assertEqual(view["done"][0]["week_count"], 3)
        self.assertEqual(view["missed"][0]["date"], str(offset(-1)))
        self.assertIn("1/3 last week", self.invoke("today"))

    def test_weekly_skip_snoozes_today_but_not_tomorrow(self):
        self.invoke("add", "Read", "--target-per-week", 3, "--started", MONDAY)
        self.invoke("skip", 1, MONDAY)
        self.assertEqual(len(self.report("today", today=MONDAY)["skipped"]), 1)
        self.assertEqual(len(self.report("today")["due"]), 1)

    def test_heatmap_marks_off_missed_today_and_outside_dates(self):
        self.invoke("add", "Walk", "--started", offset(-6), "--schedule", "weekdays")
        self.invoke("check", 1, offset(-6))
        self.invoke("skip", 1, offset(-4))
        rows = self.report("calendar", 1, "--weeks", 2)["weeks"]
        self.assertEqual(rows, [{"monday": str(offset(-7)), "days": " #xsx--"}, {"monday": str(MONDAY), "days": "x?     "}])
        self.assertIn("x ?", self.invoke("heatmap", 1, "--weeks", 1))

    def test_weekly_heatmap_shows_status_and_total(self):
        self.invoke("sample")
        rows = self.report("heatmap", 2, "--weeks", 3)["weeks"]
        self.assertNotIn("status", rows[0])
        self.assertEqual([(row["count"], row["status"]) for row in rows[1:]], [(3, "done"), (2, "due")])
        self.assertIn("2/3 due", self.invoke("heatmap", 2))

    def test_text_and_json_reports_agree(self):
        self.invoke("sample")
        self.assertIn("Read chapters", self.invoke("list"))
        self.assertIn("66.67% (2/3)", self.invoke("stats", 3))
        self.assertIn("Before breakfast", self.invoke("show", 3))
        self.assertEqual(self.habit(3)["completion"], self.report("stats", "Stretch")["habits"][0]["completion"])


class StorageTests(StreakLineCase):
    def assert_corrupt(self, data):
        raw = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.db.write_bytes(raw)
        self.assertIn("invalid database", self.invoke("sample", "--force", status=1))
        self.assertEqual(self.db.read_bytes(), raw)

    def test_missing_parent_and_directory_are_file_errors(self):
        missing = self.base / "missing" / "data.json"
        self.invoke("add", "Walk", db=missing, status=1)
        self.assertFalse(missing.parent.exists())
        self.invoke("list", db=self.base, status=1)

    def test_invalid_bytes_nested_duplicate_keys_and_malformed_json(self):
        for raw in (b"", b"{", b"\xff", b"null", b"[]", b"[" * 2000,
                    b'{"version":1,"version":1,"next_id":1,"habits":[]}',
                    b'{"version":1,"next_id":2,"habits":[{"id":1,"id":1}]}'):
            with self.subTest(raw=raw[:80]):
                self.assert_corrupt(raw)
        self.assertIn("duplicate JSON key", self.invoke("list", status=1))

    def test_unknown_version_invalid_counter_and_wrong_top_level_shape(self):
        self.invoke("add", "Read")
        valid = self.data()
        self.assertEqual(valid["version"], 1)
        for changes in ({"version": 2}, {"version": True}, {"version": 1.0}, {"extra": 1}, {"habits": {}},
                        {"next_id": 1}, {"next_id": False}, {"next_id": 2.0}, {"next_id": "2"}):
            with self.subTest(changes=changes):
                self.assert_corrupt({**valid, **changes})
        del valid["next_id"]
        self.assert_corrupt(valid)

    def test_strict_habit_fields_and_mutually_exclusive_frequency(self):
        self.invoke("add", "Read")
        valid = self.data()
        habit = valid["habits"][0]
        for changes in ({"id": True}, {"id": 0}, {"name": " "}, {"name": " Read"}, {"started": 20261229},
                        {"schedule": "mon,tue,mon"}, {"schedule": None}, {"schedule": ["mon"]},
                        {"target_per_week": 2}, {"target_per_week": True, "schedule": None},
                        {"target_per_week": -1, "schedule": None}, {"archived": 0}, {"notes": None},
                        {"notes": "\ud800"}, {"notes": "\x1b"}, {"checkins": {}}, {"extra": None}):
            with self.subTest(changes=changes):
                self.assert_corrupt({**valid, "habits": [{**habit, **changes}]})
        del habit["notes"]
        self.assert_corrupt(valid)

    def test_duplicate_database_ids_and_casefolded_names(self):
        self.invoke("add", "Read")
        valid = self.data()
        valid["next_id"] = 3
        original = valid["habits"][0]
        for changes in ({"name": "Walk"}, {"name": "read", "id": 2}):
            self.assert_corrupt({**valid, "habits": [original, {**original, **changes}]})

    def test_checkin_schema_dates_counts_and_flags_are_validated_on_load(self):
        self.invoke("add", "Read")
        self.invoke("check", 1)
        valid = self.data()
        habit = valid["habits"][0]
        entry = habit["checkins"][0]
        for changes in ({"date": "2026-02-30"}, {"date": str(MONDAY)}, {"skipped": 0}, {"skipped": True},
                        {"count": 0}, {"count": 1.0}, {"count": True}, {"count": -1}, {"note": []}, {"extra": 0}):
            with self.subTest(changes=changes):
                habit["checkins"] = [{**entry, **changes}]
                self.assert_corrupt(valid)
        for entries in ([entry, entry], [None], [{"date": str(TODAY)}]):
            habit["checkins"] = entries
            self.assert_corrupt(valid)

    def test_corruption_blocks_normal_changes_reads_and_export(self):
        self.db.write_bytes(b"not a database")
        for args in (("list",), ("add", "Walk"), ("export", self.csv, "--force"), ("import", self.csv)):
            self.assertIn("invalid database", self.invoke(*args, status=1))
        self.assertEqual(self.db.read_bytes(), b"not a database")
        self.assertFalse(self.csv.exists())

    def test_sample_path_overrides_db_and_force_replaces_only_valid_data(self):
        self.invoke("add", "Read")
        original = self.db.read_bytes()
        self.assertIn("--force", self.invoke("sample", status=1))
        other = self.base / "sample.json"
        self.assertEqual(self.report("sample", other), {"sampled": 4})
        expected = other.read_bytes()
        self.assertEqual(self.db.read_bytes(), original)
        self.invoke("sample", "--force")
        self.assertEqual(self.db.read_bytes(), expected)
        other.write_bytes(b"bad")
        self.invoke("sample", other, "--force", status=1)
        self.assertEqual(other.read_bytes(), b"bad")
        self.assertEqual(self.db.read_bytes(), expected)

    def test_valid_empty_database_accepts_sample_without_force(self):
        self.invoke("add", "Read")
        self.invoke("delete", 1, "--force")
        self.assertEqual(self.invoke("sample"), "sampled 4 habits\n")
        self.assertEqual(self.data()["next_id"], 5)

    def test_symlinks_including_broken_links_cannot_be_destinations(self):
        target = self.base / "target.json"
        self.db.symlink_to(target)
        self.invoke("add", "Walk", status=1)
        self.assertFalse(target.exists())
        self.invoke("add", "Read", db=target)
        before = target.read_bytes()
        self.assertIn("symlink", self.invoke("sample", "--force", status=1))
        self.csv.symlink_to(target)
        self.invoke("export", self.csv, "--force", db=target, status=1)
        self.assertEqual(target.read_bytes(), before)
        self.assertTrue(self.csv.is_symlink())

    def test_failed_replace_uses_same_directory_and_cleans_up(self):
        self.invoke("add", "Read")
        before = self.db.read_bytes()
        with patch("streakline.storage.os.replace", side_effect=OSError("simulated failure")) as replace_file:
            self.assertIn("simulated failure", self.invoke("check", 1, status=1))
        source, destination = replace_file.call_args.args
        self.assertEqual(source.parent, self.db.parent)
        self.assertEqual(destination, self.db)
        self.assertEqual(list(self.base.iterdir()), [self.db])
        self.assertEqual(self.db.read_bytes(), before)

    def test_failed_flush_does_not_create_partial_database(self):
        with patch("streakline.storage.os.fsync", side_effect=OSError("disk full")):
            self.assertIn("disk full", self.invoke("sample", status=1))
        self.assertEqual(list(self.base.iterdir()), [])


class CsvTests(StreakLineCase):
    def write_rows(self, *rows, header=CSV_FIELDS):
        with self.csv.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=header)
            writer.writeheader()
            writer.writerows(rows)

    def habit_row(self, **changes):
        return {"type": "habit", "id": 2, "name": "Read", "started": str(MONDAY),
                "schedule": "weekdays", "archived": "false", **changes}

    def check_row(self, **changes):
        return {"type": "check", "id": 2, "date": str(TODAY), "count": 2, **changes}

    def round_trip(self):
        restored = self.base / "restored.json"
        exported = self.base / "again.csv"
        self.invoke("export", self.csv)
        self.invoke("import-csv", self.csv, db=restored)
        self.invoke("export-csv", exported, db=restored)
        self.assertEqual(exported.read_bytes(), self.csv.read_bytes())
        self.assertEqual(restored.read_bytes(), self.db.read_bytes())

    def test_export_round_trip_with_mixed_schedules_skips_notes_and_archives(self):
        self.invoke("sample")
        self.invoke("add", 'Écrire, "matin"', "--started", MONDAY, "--notes", 'a\r\n"b",\t🌿', "--schedule", "mon,tue")
        self.invoke("skip", 5, "--note", "café, repos\nnext")
        self.invoke("check", 5, MONDAY, "--count", 12, "--note", "comma, tab\t quote\"")
        self.round_trip()
        with self.csv.open(encoding="utf-8", newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual([row["type"] for row in rows[-3:]], ["habit", "check", "skip"])
        self.assertEqual(rows[-3]["notes"], 'a\r\n"b",\t🌿')
        self.assertEqual(rows[-1]["count"], "0")

    def test_round_trip_keeps_counter_after_deleting_highest_id(self):
        self.invoke("sample")
        self.invoke("delete", 4, "--yes")
        self.round_trip()
        self.assertIn("next_id,5,", self.csv.read_text(encoding="utf-8"))

    def test_empty_history_and_large_notes_round_trip(self):
        previous = csv.field_size_limit()
        self.invoke("add", "Read", "--notes", "a" * 150000)
        self.round_trip()
        self.assertEqual(csv.field_size_limit(), previous)

    def test_appends_unique_ids_and_advances_counter_with_reordered_header(self):
        self.invoke("add", "Walk")
        self.write_rows(self.habit_row(id=9), self.check_row(id=9), self.habit_row(name="Run"),
                        header=tuple(reversed(CSV_FIELDS)))
        self.assertEqual(self.report("import", self.csv), {"imported": 2})
        self.assertEqual([row["name"] for row in self.report("list")["habits"]], ["Walk", "Run", "Read"])
        self.assertEqual(self.habit(9)["checkins"][0]["count"], 2)
        self.assertEqual(self.report("add", "Meditate"), {"added": 10})

    def test_duplicate_id_or_name_in_destination_rejects_entire_batch(self):
        self.invoke("add", "Walk")
        before = self.db.read_bytes()
        for conflict in (self.habit_row(id=1, name="Other"), self.habit_row(id=8, name=" wAlK ")):
            self.write_rows(self.habit_row(), self.check_row(), conflict)
            self.assertIn("duplicate habit", self.invoke("import", self.csv, status=1))
            self.assertEqual(self.db.read_bytes(), before)

    def test_bad_late_row_never_triggers_a_write(self):
        self.invoke("add", "Walk")
        before = self.db.read_bytes()
        bad_rows = (
            self.habit_row(name="Other"), self.habit_row(id=3, name="read"), self.check_row(),
            self.check_row(id=1), self.check_row(id=3), self.check_row(date=offset(-1)),
            self.check_row(date="bad"), self.check_row(date=MONDAY, count=0),
            self.check_row(date=MONDAY, count="1.5"), self.check_row(date=MONDAY, type="skip", count=1),
            self.check_row(date=MONDAY, name="ignored"), self.check_row(type="unknown"),
            {"type": "next_id", "id": 2}, {"type": "next_id", "id": 3, "note": "ignored"},
        )
        for row in bad_rows:
            with self.subTest(row=row), patch("streakline.cli.write_database") as save:
                self.write_rows(self.habit_row(), self.check_row(), row)
                self.assertIn("CSV line", self.invoke("import", self.csv, status=1))
                save.assert_not_called()
                self.assertEqual(self.db.read_bytes(), before)

    def test_habit_fields_validated_in_csv(self):
        for changes in ({"id": ""}, {"id": 0}, {"started": "2026-13-01"}, {"name": "  "}, {"schedule": ""},
                        {"schedule": "noday"}, {"target_per_week": 2}, {"target_per_week": -1, "schedule": ""},
                        {"archived": "no"}, {"note": "ignored"}, {"date": TODAY}, {"notes": "\x00"}):
            with self.subTest(changes=changes):
                self.write_rows(self.habit_row(**changes))
                self.assertIn("CSV line 2", self.invoke("import", self.csv, status=1))
                self.assertFalse(self.db.exists())

    def test_rejects_orphan_entries_and_repeated_counter(self):
        counter = {"type": "next_id", "id": 3}
        for rows in ((self.check_row(), self.habit_row()), (self.habit_row(), counter, counter)):
            self.write_rows(*rows)
            self.invoke("import", self.csv, status=1)
            self.assertFalse(self.db.exists())

    def test_rejects_bad_header_encoding_row_width_and_quoting(self):
        header = ",".join(CSV_FIELDS).encode() + b"\n"
        for raw in (b"", b"id,name\n", header.replace(b"count", b"extra"), header.replace(b"count", b"date"),
                    header + b"\xff", header + b"habit,1\n", header + b"," * 11 + b"\n", header + b'"open quote'):
            with self.subTest(raw=raw):
                self.csv.write_bytes(raw)
                self.invoke("import", self.csv, status=1)
                self.assertFalse(self.db.exists())

    def test_export_needs_force_and_cannot_clobber_db_or_hardlink(self):
        self.invoke("sample")
        original = self.db.read_bytes()
        self.csv.write_bytes(b"existing")
        self.assertIn("--force", self.invoke("export", self.csv, status=1))
        self.assertEqual(self.csv.read_bytes(), b"existing")
        self.invoke("export", self.csv, "--force")
        self.assertTrue(self.csv.read_bytes().startswith(b"type,id,"))
        other = self.base / "alias"
        os.link(self.db, other)
        for path in (self.db, other):
            self.assertIn("over the database", self.invoke("export", path, "--force", status=1))
            self.assertEqual(path.read_bytes(), original)

    def test_failed_csv_replacement_preserves_existing_export(self):
        self.invoke("sample")
        self.csv.write_bytes(b"previous export")
        with patch("streakline.storage.os.replace", side_effect=OSError("cannot replace")):
            self.invoke("export", self.csv, "--force", status=1)
        self.assertEqual(self.csv.read_bytes(), b"previous export")
        self.assertEqual(set(self.base.iterdir()), {self.csv, self.db})
