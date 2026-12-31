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

from leafledger.cli import main
from leafledger.models import TASKS, Entry, Plan, Plant, parse_date, positive_int
from leafledger.storage import CSV_FIELDS, Database, load_database, write_database


TODAY = date(2026, 12, 31)


def day(offset):
    return TODAY + timedelta(days=offset)


WATER = Plan(1, "water", 7, day(-10), day(-10))


class ModelTests(unittest.TestCase):
    def test_strict_calendar_dates(self):
        self.assertEqual(parse_date("2024-02-29"), date(2024, 2, 29))
        for value in ("2023-02-29", "20241201", "2026-W01-1", "2026-1-01", " 2026-01-01", "", None, 0):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "YYYY-MM-DD"):
                parse_date(value)

    def test_positive_decimal_arguments(self):
        self.assertEqual(positive_int("12"), 12)
        for value in ("0", "-1", "+3", "3.0", "", " 1", "1_2", "２"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                positive_int(value)

    def test_plant_types_and_canonical_text(self):
        plant = Plant(1, "Aloe", notes="first\r\nsecond\t🌱")
        for changes in ({"id": True}, {"id": 0}, {"name": ""}, {"name": " Aloe"}, {"name": "A\nB"},
                        {"location": None}, {"species": 4}, {"notes": "a\x00"}, {"notes": []},
                        {"archived": 1}, {"acquired": datetime(2026, 1, 1)}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(plant, **changes)

    def test_plan_identities_are_casefolded_only_for_custom_labels(self):
        custom = replace(WATER, task="custom", label="Straße")
        self.assertEqual(custom.key, (1, "custom", "strasse"))
        for changes in ({"task": "custom"}, {"task": "feed"}, {"task": []}, {"label": "tea"},
                        {"task": "custom", "label": "  "}, {"task": "custom", "label": "a\nb"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(WATER, **changes)

    def test_schedule_fields_are_strict(self):
        for changes in ({"plant_id": False}, {"interval": True}, {"interval": 0}, {"interval": -2},
                        {"interval": 2.5}, {"enabled": 1}, {"start": TODAY}, {"anchor": None},
                        {"snooze_until": "2027-01-01"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(WATER, **changes)

    def test_leap_days_and_year_boundaries(self):
        start = date(2024, 2, 28)
        self.assertEqual(Plan(1, "mist", 1, start, start).due, date(2024, 2, 29))
        self.assertEqual(replace(WATER, anchor=TODAY).due, date(2027, 1, 7))

    def test_due_date_cannot_overflow_calendar(self):
        self.assertEqual(replace(WATER, interval=(date.max - WATER.anchor).days).due, date.max)
        for interval in ((date.max - WATER.anchor).days + 1, 10**100):
            with self.assertRaisesRegex(ValueError, "due date"):
                replace(WATER, interval=interval)

    def test_snooze_defers_but_never_advances(self):
        self.assertEqual(WATER.snooze(TODAY, TODAY).due, TODAY)
        later = replace(WATER, anchor=TODAY)
        self.assertEqual(later.snooze(day(1), TODAY).due, day(7))
        self.assertEqual(later.snooze(day(9), TODAY).due, day(9))
        self.assertEqual(later.snooze(day(9), TODAY).snooze(None, TODAY), later)
        with self.assertRaisesRegex(ValueError, "past"):
            WATER.snooze(day(-1), TODAY)

    def test_completion_snapshots_due_resets_snooze_and_uses_actual_date(self):
        plan = WATER.snooze(day(2), TODAY)
        updated, entry = plan.complete(day(-1), TODAY, "250ml", "dry")
        self.assertEqual(updated, replace(WATER, anchor=day(-1)))
        self.assertEqual(updated.due, day(6))
        self.assertEqual(entry, Entry(1, "water", "", day(-1), day(2), "250ml", "dry"))
        self.assertTrue(entry.on_time)
        self.assertEqual(plan.due, day(2))

    def test_completion_on_due_date_counts_as_on_time(self):
        for offset, expected in ((-10, True), (-4, True), (-3, True), (-2, False)):
            updated, entry = WATER.complete(day(offset), TODAY)
            self.assertEqual(entry.on_time, expected)
            self.assertEqual(updated.due, day(offset + 7))

    def test_log_types_and_controls(self):
        entry = Entry(1, "water", "", TODAY, day(-1), note="A\nB")
        for changes in ({"amount": "a\nb"}, {"note": "\x1b"}, {"date": False}, {"due": None},
                        {"retired": 0}, {"plant_id": -1}, {"task": "custom"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replace(entry, **changes)


class LeafLedgerCase(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(sandbox.cleanup)
        self.base = Path(sandbox.name)
        self.db = self.base / "plants.json"
        self.csv = self.base / "plants.csv"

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
            self.assertIn("leafledger", errors.getvalue())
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

    def water(self):
        self.invoke("add", "Fern")
        self.invoke("plan", 1, "water", "--interval", 7, "--anchor", day(-10))


class PlantTests(LeafLedgerCase):
    def test_missing_database_is_empty_and_read_only(self):
        self.assertIn("No matching records", self.invoke("list"))
        for command, key in (("list", "plants"), ("due", "tasks"), ("agenda", "tasks"),
                             ("history", "history"), ("stats", "plants")):
            result = self.report(command)
            self.assertEqual(result["as_of"], str(TODAY))
            self.assertEqual(result[key], [])
        self.assertFalse(self.db.exists())

    def test_default_path_and_local_clock(self):
        with patch("leafledger.cli.date") as clock, redirect_stdout(io.StringIO()):
            clock.today.return_value = TODAY
            original = Path.cwd()
            try:
                os.chdir(self.base)
                self.assertEqual(main(["add", "Aloe"]), 0)
                self.assertEqual(main(["plan", "1", "water", "--interval", "4"]), 0)
            finally:
                os.chdir(original)
        database = load_database(self.base / "leafledger.json")
        self.assertEqual(database.get_plan(1, "water").anchor, TODAY)

    def test_globals_after_command_override_earlier_flags(self):
        other = self.base / "other.json"
        self.assertEqual(json.loads(self.invoke("add", "Aloe", "--json", "--db", other)), {"added": 1})
        result = self.report("plan", 1, "prune", "--db", other, "--interval", 3, "--today", day(-2))
        self.assertEqual(result["plan"]["due"], str(day(1)))
        self.assertFalse(self.db.exists())

    def test_bad_syntax_is_usage_error_without_writes(self):
        for args in ((), ("bogus",), ("add", "  "), ("show", 0), ("edit", 1), ("edit-plan", 1, "mist"),
                     ("add", "Fern", "--acquired", "2026-02-29"), ("list", "--today", "20261231"),
                     ("agenda", "--days", 0), ("show", 1, "--limit", -1), ("plan", 1, "water", "--interval", 0),
                     ("done", 1, "feed"), ("snooze", 1, "mist"), ("edit-plan", 1, "mist", "--disable", "--enable")):
            with self.subTest(args=args):
                self.invoke(*args, status=2)
        self.assertFalse(self.db.exists())

    def test_add_edit_and_clear_metadata_without_affecting_care(self):
        self.invoke("add", " Fern ", "--location", " Study ", "--species", "Boston fern", "--notes", "A\nB",
                    "--acquired", day(-45))
        self.invoke("plan", 1, "rotate", "--interval", 7)
        self.invoke("done", 1, "rotate")
        before = self.data()
        self.assertEqual(before["plants"][0], {"id": 1, "name": "Fern", "location": "Study", "species": "Boston fern",
                                              "notes": "A\nB", "acquired": str(day(-45)), "archived": False})
        self.invoke("edit", 1, "--name", "Fronds", "--location", "", "--notes", "", "--species", "", "--acquired", "")
        self.assertEqual(load_database(self.db).get(1), Plant(1, "Fronds"))
        self.assertEqual(self.data()["plans"], before["plans"])
        self.assertEqual(self.data()["log"], before["log"])
        self.assertIn("Fronds", self.invoke("history"))

    def test_duplicate_names_rejected_on_add_edit_and_unarchive(self):
        self.invoke("add", "Straße")
        self.assertIn("duplicate active", self.unchanged("add", " STRASSE "))
        self.invoke("add", "Aloe")
        self.unchanged("edit", 2, "--name", "strasse")
        self.invoke("archive", 1)
        self.invoke("add", "STRASSE")
        self.unchanged("unarchive", 1)
        self.invoke("edit", 1, "--name", "Fern")
        self.invoke("unarchive", 1)
        self.assertEqual(len(self.report("list")["plants"]), 3)

    def test_archive_hides_reminders_and_stats_not_log(self):
        self.invoke("sample")
        self.invoke("archive", 2)
        for command, key in (("list", "plants"), ("due", "tasks"), ("agenda", "tasks"), ("stats", "plants")):
            self.assertNotIn("Pothos", [row["name"] for row in self.report(command)[key]])
            self.assertIn("Pothos", [row["name"] for row in self.report(command, "--all")[key]])
        self.assertEqual(self.report("stats")["total"]["completions"], 2)
        self.assertEqual(self.report("stats", "--all")["total"]["completions"], 3)
        self.assertEqual(len(self.report("history", "--plant", 2)["history"]), 1)
        self.assertIn("archived", self.invoke("show", 2))
        self.invoke("unarchive", 2)
        self.assertEqual(self.report("due")["tasks"][-1]["due"], str(TODAY))

    def test_remove_requires_full_confirmation_and_cascades_only_one_plant(self):
        self.invoke("sample")
        self.unchanged("remove", 2, status=2)
        self.unchanged("remove", 2, "--ye", status=2)
        self.invoke("remove", 2, "--yes")
        data = self.data()
        self.assertEqual([plant["id"] for plant in data["plants"]], [1, 3])
        for key in ("plans", "log"):
            self.assertEqual({row["plant_id"] for row in data[key]}, {1, 3})
        self.invoke("remove", 3, "--yes")
        self.assertEqual(self.report("add", "Cactus"), {"added": 4})

    def test_unknown_plant_and_unknown_plan_errors(self):
        self.water()
        for args in (("show", 2), ("history", "--plant", 2), ("done", 2, "mist"),
                     ("plan", 2, "water", "--interval", 1), ("remove", 2, "--yes")):
            self.assertIn("no plant with id 2", self.unchanged(*args))
        self.assertIn("no 'mist' plan", self.unchanged("done", 1, "mist"))
        self.assertIn("no 'Dust' plan", self.unchanged("remove-plan", 1, "custom", "--label", "Dust", "--yes"))

    def test_missing_parent_and_unreadable_path(self):
        self.invoke("add", "Fern", db=self.base / "missing" / "file", status=1)
        self.invoke("list", db=self.base, status=1)
        self.assertFalse(self.db.exists())

    def test_sample_targets_selected_file_and_requires_force_for_nonempty_database(self):
        other = self.base / "other.json"
        self.invoke("sample", other)
        self.assertFalse(self.db.exists())
        original = other.read_bytes()
        self.invoke("sample", other, status=1)
        self.assertEqual(other.read_bytes(), original)
        self.invoke("sample", other, "--force", today=day(1))
        self.assertNotEqual(other.read_bytes(), original)
        self.invoke("sample", other, "--force")
        self.assertEqual(other.read_bytes(), original)

    def test_sample_accepts_valid_empty_db_but_rejects_calendar_overflow(self):
        write_database(self.db, Database())
        self.assertEqual(self.report("sample"), {"sampled": 3})
        for when in (date.min, date.max):
            self.unchanged("sample", "--force", today=when)


class PlanTests(LeafLedgerCase):
    def setUp(self):
        super().setUp()
        self.water()

    def test_all_task_types_and_custom_case_insensitive_lookup(self):
        for task in TASKS[1:-1]:
            self.invoke("plan", 1, task, "--interval", 10)
        for label in ("Wipe leaves", "Check roots"):
            self.invoke("plan", 1, "custom", "--label", label, "--interval", 2)
        self.assertEqual(len(self.report("show", 1)["plans"]), 8)
        entry = self.report("done", 1, "custom", "--label", "WIPE LEAVES")["done"]
        self.assertEqual((entry["task"], entry["label"]), ("custom", "Wipe leaves"))

    def test_plan_identity_includes_plant_and_casefolded_label(self):
        self.unchanged("plan", 1, "water", "--interval", 12, "--disabled")
        self.invoke("add", "Palm")
        self.invoke("plan", 2, "water", "--interval", 12)
        self.invoke("plan", 1, "custom", "--label", "Dust", "--interval", 20)
        self.assertIn("duplicate plan", self.unchanged("plan", 1, "custom", "--label", "dust", "--interval", 2))

    def test_custom_tasks_require_labels_and_builtins_reject_them(self):
        self.assertIn("label", self.unchanged("plan", 1, "custom", "--interval", 4))
        self.assertIn("label", self.unchanged("done", 1, "custom"))
        self.unchanged("plan", 1, "mist", "--label", "Morning", "--interval", 1)
        self.unchanged("done", 1, "water", "--label", "Rain")

    def test_edit_recomputes_from_anchor_and_pausing_does_not_move_it(self):
        self.invoke("edit-plan", 1, "water", "--interval", 10, "--disable")
        self.assertEqual(self.report("due")["tasks"], [])
        self.assertIsNone(self.report("list")["plants"][0]["next_due"])
        self.assertEqual(self.report("stats")["total"]["overdue"], 0)
        self.assertIn("disabled", self.unchanged("done", 1, "water"))
        self.invoke("edit-plan", 1, "water", "--enable")
        self.assertEqual(self.report("due")["tasks"][0]["due"], str(TODAY))
        self.assertIn("archived", self.invoke("archive", 1))
        self.assertIn("archived", self.unchanged("done", 1, "water"))

    def test_snooze_today_later_clear_and_expired(self):
        self.unchanged("snooze", 1, "water", "--until", day(-1))
        self.invoke("snooze", 1, "water", "--until", TODAY)
        self.assertEqual(self.report("due")["tasks"][0]["days_overdue"], 0)
        self.invoke("snooze", 1, "water", "--until", day(2))
        self.assertEqual(self.report("due")["tasks"], [])
        self.assertEqual(self.report("due", today=day(3))["tasks"][0]["days_overdue"], 1)
        self.invoke("snooze", 1, "water", "--clear")
        self.assertEqual(self.report("due")["tasks"][0]["days_overdue"], 3)

    def test_done_snapshots_snoozed_due_and_keeps_amount_and_note(self):
        self.invoke("snooze", 1, "water", "--until", day(4))
        result = self.report("done", 1, "water", "--date", day(-2), "--amount", "250ml", "--note", "Dry\nsoil")
        self.assertEqual(result["next_due"], str(day(5)))
        plan = self.report("show", 1)["plans"][0]
        self.assertEqual((plan["start"], plan["anchor"], plan["snooze_until"]), (str(day(-10)), str(day(-2)), None))
        self.invoke("edit-plan", 1, "water", "--interval", 1)
        entry = self.report("history")["history"][0]
        self.assertEqual((entry["due"], entry["on_time"], entry["amount"], entry["note"]),
                         (str(day(4)), True, "250ml", "Dry\nsoil"))

    def test_no_future_pre_start_or_out_of_order_completions(self):
        self.assertIn("future", self.unchanged("done", 1, "water", "--date", day(1)))
        self.assertIn("anchor", self.unchanged("done", 1, "water", "--date", day(-11)))
        self.invoke("done", 1, "water", "--date", day(-4))
        self.assertIn("anchor", self.unchanged("done", 1, "water", "--date", day(-5)))
        self.invoke("done", 1, "water", "--date", day(-4))
        self.assertEqual(len(self.data()["log"]), 2)

    def test_guarded_plan_removal_preserves_log_across_recreation(self):
        self.invoke("done", 1, "water")
        self.unchanged("remove-plan", 1, "water", status=2)
        self.invoke("remove-plan", 1, "water", "--yes")
        self.assertEqual(self.report("show", 1)["plans"], [])
        self.assertTrue(self.report("history")["history"][0]["retired"])
        self.invoke("plan", 1, "water", "--interval", 2, "--anchor", day(-3))
        self.invoke("done", 1, "water", "--date", day(-1))
        self.assertEqual(self.report("stats")["total"]["completions"], 2)
        self.invoke("remove", 1, "--yes")
        self.assertEqual(self.data()["log"], [])

    def test_calendar_overflow_on_add_edit_or_done_leaves_no_partial_log(self):
        self.unchanged("plan", 1, "prune", "--interval", 1, today=date.max)
        self.unchanged("edit-plan", 1, "water", "--interval", 10**40)
        self.unchanged("done", 1, "water", today=date.max)


class ReportTests(LeafLedgerCase):
    def setUp(self):
        super().setUp()
        self.invoke("sample")

    def test_list_uses_earliest_enabled_task_or_null(self):
        self.invoke("add", "Palm")
        self.invoke("plan", 4, "prune", "--interval", 1, "--disabled")
        self.invoke("edit-plan", 2, "water", "--disable")
        rows = self.report("list")["plants"]
        self.assertEqual([(row["task"], row["next_due"]) for row in rows], [
            ("water", str(day(-2))), ("rotate", str(day(3))), ("water", str(day(7))), (None, None)])
        self.assertIn("Palm", self.invoke("list"))

    def test_due_includes_today_sorted_by_due_then_id_and_task(self):
        for plant_id, task in ((3, "repot"), (2, "mist"), (2, "fertilize")):
            self.invoke("plan", plant_id, task, "--anchor", day(-8), "--interval", 2)
        before = self.db.read_bytes()
        rows = self.report("due")["tasks"]
        self.assertEqual([(row["plant_id"], row["task"], row["days_overdue"]) for row in rows], [
            (2, "fertilize", 6), (2, "mist", 6), (3, "repot", 6), (1, "water", 2), (2, "water", 0)])
        self.assertEqual(self.db.read_bytes(), before)

    def test_agenda_includes_today_excludes_overdue_and_right_endpoint(self):
        self.assertEqual([row["due"] for row in self.report("agenda", "--days", 1)["tasks"]], [str(TODAY)])
        rows = self.report("agenda")["tasks"]
        self.assertEqual([row["due"] for row in rows], [str(TODAY), str(day(3)), str(day(4))])
        self.assertEqual([row["days_until"] for row in rows], [0, 3, 4])
        self.assertEqual(rows[2]["label"], "Wipe leaves")
        self.assertEqual(len(self.report("agenda", "--days", 8)["tasks"]), 4)
        self.assertEqual(self.report("agenda", "--days", 100, today=date.max)["tasks"], [])

    def test_show_has_all_plans_and_limits_only_recent_log(self):
        self.invoke("done", 1, "water", "--note", "newest")
        result = self.report("show", 1, "--limit", 1)
        self.assertEqual([row["enabled"] for row in result["plans"]], [True, False])
        self.assertEqual([row["note"] for row in result["history"]], ["newest"])
        text = self.invoke("show", 1)
        for value in ("Boston fern", "Bathroom", "Keep soil", "disabled", "newest"):
            self.assertIn(value, text)

    def test_history_combines_filters_inclusive_with_newest_first(self):
        self.invoke("done", 2, "water", "--note", "first")
        self.invoke("done", 2, "water", "--note", "second")
        self.invoke("done", 2, "rotate")
        rows = self.report("log", "--plant", 2, "--task", "water", "--from", day(-7), "--to", TODAY)["history"]
        self.assertEqual([row["note"] for row in rows], ["second", "first", ""])
        rows = self.report("history", "--from", day(-7), "--to", day(-7))["history"]
        self.assertEqual([row["plant_id"] for row in rows], [3, 2])
        self.unchanged("history", "--from", TODAY, "--to", day(-1))

    def test_history_custom_filter_and_multiline_display(self):
        self.invoke("done", 2, "custom", "--label", "wipe leaves", "--note", "A\tB\r\nC")
        rows = self.report("history", "--label", "WIPE LEAVES")["history"]
        self.assertEqual([row["label"] for row in rows], ["Wipe leaves"])
        self.assertIn(r"A\tB\r\nC", self.invoke("history", "--task", "custom"))
        self.unchanged("history", "--task", "water", "--label", "Dust", status=2)

    def test_stats_weight_completions_and_distinguish_no_data_from_zero(self):
        self.invoke("add", "Cactus")
        self.invoke("done", 1, "water")
        result = self.report("stats")
        self.assertEqual([row["on_time_pct"] for row in result["plants"]], [50, 0, 100, None])
        self.assertEqual(result["total"], {"completions": 4, "on_time": 2, "on_time_pct": 50,
                                           "overdue": 0, "most_neglected": None})
        self.assertIn("50.00% (2/4)", self.invoke("stats"))

    def test_neglect_is_longest_current_delay_not_most_completions(self):
        for plant_id in (3, 2):
            self.invoke("plan", plant_id, "custom", "--label", "Dust", "--interval", 3, "--anchor", day(-12))
        self.invoke("plan", 3, "rotate", "--interval", 5, "--anchor", day(-10))
        result = self.report("stats")
        self.assertEqual([row["overdue"] for row in result["plants"]], [1, 1, 2])
        self.assertEqual(result["total"]["overdue"], 4)
        worst = result["total"]["most_neglected"]
        self.assertEqual((worst["name"], worst["label"], worst["days_overdue"]), ("Pothos", "Dust", 9))
        self.assertEqual(result["plants"][2]["most_neglected"]["label"], "Dust")

    def test_stats_cutoff_and_disabled_history(self):
        self.invoke("edit-plan", 1, "water", "--disable")
        summary = self.report("stats")["total"]
        self.assertEqual((summary["on_time_pct"], summary["overdue"]), (66.67, 0))
        self.assertEqual(self.report("stats", today=day(-7))["total"]["completions"], 2)
        self.assertIsNone(self.report("stats", today=day(-8))["total"]["on_time_pct"])


class StorageTests(LeafLedgerCase):
    def assert_invalid(self, data):
        self.db.write_text(json.dumps(data), encoding="utf-8")
        self.assertIn("invalid database", self.unchanged("sample", "--force"))

    def test_atomic_replace_uses_a_flushed_file_beside_the_db(self):
        with patch("leafledger.storage.os.fsync", wraps=os.fsync) as sync, \
                patch("leafledger.storage.os.replace", wraps=os.replace) as move:
            self.invoke("add", "Fern")
        sync.assert_called_once()
        move.assert_called_once()
        source, destination = move.call_args.args
        self.assertEqual((source.parent, destination), (self.base, self.db))
        self.assertEqual(list(self.base.iterdir()), [self.db])
        self.assertEqual(load_database(self.db).get(1), Plant(1, "Fern"))

    def test_replace_failure_preserves_original_and_removes_temp_file(self):
        self.water()
        with patch("leafledger.storage.os.replace", side_effect=OSError("replace failed")):
            self.assertIn("replace failed", self.unchanged("done", 1, "water"))
        self.assertEqual(list(self.base.iterdir()), [self.db])

    def test_fsync_failure_leaves_no_partial_new_database(self):
        with patch("leafledger.storage.os.fsync", side_effect=OSError("disk full")):
            self.assertIn("disk full", self.invoke("sample", status=1))
        self.assertEqual(list(self.base.iterdir()), [])

    def test_direct_write_checks_existing_file_and_proposed_snapshot(self):
        self.db.write_bytes(b"not valid")
        with self.assertRaisesRegex(ValueError, "invalid database"):
            write_database(self.db, Database())
        self.assertEqual(self.db.read_bytes(), b"not valid")
        self.db.unlink()
        for database in (Database(next_id=0), Database(plants={2: Plant(1, "Fern")}),
                         Database(plans={WATER.key: WATER})):
            with self.assertRaises(ValueError):
                write_database(self.db, database)
        self.assertFalse(self.db.exists())

    def test_corrupt_bytes_and_duplicate_keys_never_overwritten(self):
        self.invoke("sample")
        valid = self.db.read_bytes()
        for contents in (b"", b"\x80", b"{", b"[" * 1500, valid + b"junk",
                         valid.replace(b'"version":', b'"version": 1, "version":'),
                         valid.replace(b'"id": 1', b'"id": 1, "id": 1')):
            with self.subTest(prefix=contents[:15]):
                self.db.write_bytes(contents)
                self.assertIn("invalid database", self.unchanged("add", "Fern"))
                self.unchanged("sample", "--force")

    def test_invalid_envelopes_versions_and_counters(self):
        self.invoke("sample")
        valid = self.data()
        for changes in ({"version": 2}, {"version": True}, {"version": 1.0}, {"next_id": 3}, {"next_id": 5.0},
                        {"next_id": True}, {"plans": {}}, {"plants": None}, {"log": ""}, {"extra": []}):
            with self.subTest(changes=changes):
                self.assert_invalid({**valid, **changes})
        for data in ([], None, {}, {key: value for key, value in valid.items() if key != "log"}):
            self.assert_invalid(data)

    def test_objects_require_every_field_exact_types_and_canonical_dates(self):
        self.invoke("sample")
        valid = self.data()
        for section, changes in (("plants", {"name": " fern "}), ("plants", {"archived": 0}),
                                 ("plants", {"acquired": ""}), ("plants", {"id": True}),
                                 ("plans", {"interval": "7"}), ("plans", {"enabled": 1}),
                                 ("plans", {"task": "bogus"}), ("plans", {"snooze_until": "20261230"}),
                                 ("log", {"date": "2026-02-29"}), ("log", {"retired": 0}), ("log", {"due": None})):
            rows = valid[section]
            with self.subTest(section=section, changes=changes):
                self.assert_invalid({**valid, section: [{**rows[0], **changes}, *rows[1:]]})
        for section in ("plants", "plans", "log"):
            rows = valid[section]
            for bad in ([], {}, {**rows[0], "extra": 1}):
                self.assert_invalid({**valid, section: [bad, *rows[1:]]})

    def test_duplicate_ids_names_plans_and_orphan_references(self):
        self.water()
        self.invoke("done", 1, "water")
        data = self.data()
        plant, plan, entry = data["plants"][0], data["plans"][0], data["log"][0]
        for changes in ({"plants": [plant, plant]}, {"plants": [plant, {**plant, "id": 2, "name": "FERN"}], "next_id": 3},
                        {"plans": [plan, plan]}, {"plans": [{**plan, "plant_id": 2}]}, {"plans": []},
                        {"log": [{**entry, "plant_id": 2, "retired": True}]}, {"log": [{**entry, "task": "mist"}]}):
            with self.subTest(change=list(changes)):
                self.assert_invalid({**data, **changes})

    def test_log_dates_must_follow_start_previous_done_and_final_anchor(self):
        self.water()
        self.invoke("done", 1, "water", "--date", day(-2))
        self.invoke("done", 1, "water")
        data = self.data()
        first, last = data["log"]
        for log in ([], [first], [last, first], [{**first, "date": str(day(-11))}, last],
                    [first, {**last, "due": str(day(-2))}], [first, {**last, "date": str(day(-3))}]):
            with self.subTest(log=log):
                self.assert_invalid({**data, "log": log})

    def test_symlinks_are_refused_for_database_and_export(self):
        target = self.base / "target"
        target.write_bytes(b"keep")
        self.db.symlink_to(target)
        self.assertIn("symlink", self.invoke("sample", "--force", status=1))
        self.db.unlink()
        self.csv.symlink_to(target)
        self.assertIn("symlink", self.invoke("export", self.csv, "--force", status=1))
        self.assertEqual(target.read_bytes(), b"keep")
        self.assertTrue(self.csv.is_symlink())


class CsvTests(LeafLedgerCase):
    def write_rows(self, *rows, header=CSV_FIELDS, encoding="utf-8"):
        with self.csv.open("w", newline="", encoding=encoding) as handle:
            writer = csv.DictWriter(handle, fieldnames=header)
            writer.writeheader()
            writer.writerows(rows)

    def plant(self, plant_id=8, name="Aloe"):
        return {"type": "plant", "id": plant_id, "name": name, "archived": "false"}

    def plan(self, **changes):
        return {"type": "plan", "plant_id": 8, "task": "water", "interval": 4, "start": day(-8),
                "anchor": day(-8), "enabled": "true", **changes}

    def entry(self, **changes):
        return {"type": "log", "plant_id": 8, "task": "water", "date": day(-4), "due": day(-4),
                "retired": "false", **changes}

    def round_trip(self, today=TODAY):
        copy = self.base / "copy.json"
        second = self.base / "second.csv"
        self.invoke("export-csv", self.csv, today=today)
        self.invoke("import-csv", self.csv, db=copy, today=today)
        self.invoke("export", second, db=copy, today=today)
        self.assertEqual(copy.read_bytes(), self.db.read_bytes())
        self.assertEqual(second.read_bytes(), self.csv.read_bytes())

    def test_lossless_multiline_unicode_archived_disabled_snoozed_and_retired(self):
        self.invoke("sample")
        note = '  "First, check"\r\n🌱\tsecond\rthird\n '
        self.invoke("edit", 2, "--name", 'Pothos, "Gold"', "--notes", note)
        self.invoke("done", 1, "water", "--note", note, "--amount", "½ cup, rain")
        self.invoke("remove-plan", 3, "water", "--yes")
        self.invoke("archive", 1)
        self.round_trip(today=day(10))

    def test_round_trip_preserves_empty_database_with_id_gap(self):
        self.water()
        self.invoke("remove", 1, "--yes")
        self.round_trip()
        self.assertEqual(self.report("add", "Aloe", db=self.base / "copy.json"), {"added": 2})

    def test_large_notes_round_trip_restores_csv_limit(self):
        previous = csv.field_size_limit()
        self.invoke("add", "Fern", "--notes", "é" * (previous + 1))
        self.round_trip()
        self.assertEqual(csv.field_size_limit(), previous)

    def test_append_with_bom_reordered_header_and_noncontiguous_ids(self):
        self.water()
        self.write_rows(self.plant(), self.plan(anchor=day(-4)), self.entry(), {"type": "next_id", "id": 20},
                        header=tuple(reversed(CSV_FIELDS)), encoding="utf-8-sig")
        self.assertEqual(self.report("import", self.csv), {"imported": 1})
        self.assertEqual([row["id"] for row in self.report("list")["plants"]], [1, 8])
        self.assertEqual(self.report("add", "Mint"), {"added": 20})
        self.assertEqual(self.report("show", 8)["plans"][0]["due"], str(TODAY))

    def test_smaller_import_counter_cannot_move_destination_backwards(self):
        write_database(self.db, Database(next_id=25))
        self.write_rows(self.plant(), {"type": "next_id", "id": 9})
        self.invoke("import", self.csv)
        self.assertEqual(self.data()["next_id"], 25)

    def test_duplicate_id_or_active_name_in_file_or_destination_aborts_batch(self):
        self.water()
        for last in (self.plant(8, "Mint"), self.plant(1, "New"), self.plant(9, "fern"), self.plant(9, "ALOE")):
            with self.subTest(last=last):
                self.write_rows(self.plant(), self.plan(), last)
                self.assertIn("duplicate", self.unchanged("import", self.csv))

    def test_bad_plant_or_plan_at_end_of_batch_leaves_no_changes(self):
        self.water()
        for last in ({**self.plant(9, "Mint"), "archived": "0"}, {**self.plant(9, "Mint"), "task": "water"},
                     self.plan(enabled="True"), self.plan(interval=0), self.plan(interval="1.5"),
                     self.plan(snooze_until="2026-13-01"), self.plan(task="feed"), self.plan(task="custom"),
                     self.plan(label="no"), self.plan(start=""), self.plan(start=TODAY), self.plan(anchor=TODAY),
                     self.plan(plant_id=1), self.plan(plant_id=10)):
            with self.subTest(last=last):
                self.write_rows(self.plant(), last)
                self.assertIn("CSV line", self.unchanged("import", self.csv))

    def test_duplicate_plan_and_custom_label_collisions(self):
        for task, label in (("water", ""), ("custom", "Dust")):
            self.write_rows(self.plant(), self.plan(task=task, label=label), self.plan(task=task, label=label.upper()))
            self.assertIn("duplicate plan", self.invoke("import", self.csv, status=1))
            self.assertFalse(self.db.exists())

    def test_bad_log_cannot_attach_to_existing_or_missing_records(self):
        self.water()
        for last in (self.entry(plant_id=1), self.entry(plant_id=7, retired="true"), self.entry(task="prune"),
                     self.entry(date=day(-9)), self.entry(due=day(-8)), self.entry(amount="a\nb"),
                     self.entry(note="a\x00b"), self.entry(retired=""), self.entry(enabled="true")):
            with self.subTest(last=last):
                self.write_rows(self.plant(), self.plan(anchor=day(-4)), last)
                self.unchanged("import", self.csv)

    def test_future_log_rejected_relative_to_import_today(self):
        self.write_rows(self.plant(), self.plan(anchor=day(1)), self.entry(date=day(1)))
        self.assertIn("future", self.invoke("import", self.csv, status=1))
        self.assertFalse(self.db.exists())
        self.invoke("import", self.csv, today=day(1))
        self.assertEqual(len(self.data()["log"]), 1)

    def test_bad_counters_and_unknown_record_type_reject_whole_file(self):
        counter = {"type": "next_id", "id": 9}
        for extra in (({**counter, "id": 8},), ({**counter, "note": "oops"},), (counter, counter),
                      ({**counter, "id": "3.2"},), ({"type": "tree"},), ({},)):
            with self.subTest(extra=extra):
                self.write_rows(self.plant(), *extra)
                self.invoke("import", self.csv, status=1)
                self.assertFalse(self.db.exists())

    def test_header_width_quoting_and_encoding_errors_are_atomic(self):
        self.water()
        self.write_rows(self.plant())
        valid = self.csv.read_bytes()
        for bad in (b"", b"id,name\n", valid.replace(b"type,id", b"id,id"), valid.replace(b"type,id", b"type,x"),
                    valid + b"short,row\n", valid + b"," * len(CSV_FIELDS), valid + b'"unterminated', valid + b"\xff"):
            with self.subTest(suffix=bad[-15:]):
                self.csv.write_bytes(bad)
                self.unchanged("import", self.csv)

    def test_export_protects_database_even_with_force_and_hard_links(self):
        self.water()
        os.link(self.db, self.csv)
        for path in (self.db, self.csv):
            self.assertIn("over the database", self.unchanged("export", path, "--force"))
        self.assertTrue(self.csv.samefile(self.db))

    def test_export_requires_force_and_failed_replace_keeps_old_export(self):
        self.water()
        self.csv.write_bytes(b"original")
        self.assertIn("--force", self.unchanged("export", self.csv))
        with patch("leafledger.storage.os.replace", side_effect=OSError("busy")):
            self.unchanged("export", self.csv, "--force")
        self.assertEqual(self.csv.read_bytes(), b"original")
        self.assertEqual(set(self.base.iterdir()), {self.db, self.csv})
        self.invoke("export", self.csv, "--force")
        self.assertTrue(self.csv.read_bytes().startswith(b"type,id,name,"))


if __name__ == "__main__":
    unittest.main()
