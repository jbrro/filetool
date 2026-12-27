import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from pathlib import Path
from unittest.mock import patch

from ironlog.cli import main


class IronLogCase(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(sandbox.cleanup)
        self.base = Path(sandbox.name)
        self.db = self.base / "workouts.json"
        self.csv = self.base / "sessions.csv"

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
            self.assertIn("ironlog", errors.getvalue())
            return errors.getvalue()
        self.assertEqual(errors.getvalue(), "")
        return output.getvalue()

    def report(self, *arguments):
        return json.loads(self.invoke(*arguments, "--json"))

    def add(self, exercise="Squat", sets="5x60", when="2026-12-07", unit="kg"):
        return self.invoke("add", exercise, "--sets", sets, "--date", when, "--unit", unit)

    def data(self):
        return json.loads(self.db.read_text(encoding="utf-8"))


class SessionTests(IronLogCase):
    def test_read_missing_database_without_creating_it(self):
        self.assertIn("No matching sessions", self.invoke("list"))
        self.assertEqual(self.report("pr")["records"], [])
        self.assertFalse(self.db.exists())

    def test_add_uses_local_today_and_defaults_to_kg(self):
        with patch("ironlog.cli.date") as clock:
            clock.today.return_value = date(2026, 2, 12)
            self.invoke("add", "Row", "--sets", "8x40.50")
        record = self.data()["sessions"][0]
        self.assertEqual(record["date"], "2026-02-12")
        self.assertEqual(record["sets"], [{"reps": 8, "kg": "40.5"}])
        self.assertIsNone(record["rpe"])
        self.assertEqual(record["note"], "")

    def test_show_preserves_set_order_rpe_and_note(self):
        output = self.invoke(
            "add", "--exercise", " Bench press ", "--date", "2024-02-29", "--sets", "8X60, 8 x 60,6x65",
            "--rpe", "8.50", "--note", "Paused, no bounce",
        )
        self.assertIn("session 1", output)
        self.assertEqual(self.report("show", 1)["session"], {
            "id": 1, "date": "2024-02-29", "exercise": "Bench press", "sets": "8x60,8x60,6x65",
            "volume": "1350.00", "best_e1rm": "78.00", "rpe": "8.5", "note": "Paused, no bounce",
        })
        self.assertIn("Note: Paused, no bounce", self.invoke("show", 1))

    def test_list_newest_date_then_highest_id(self):
        self.add(when="2026-12-14")
        self.add(when="2026-12-01")
        self.add(when="2026-12-14")
        rows = self.report("list")["sessions"]
        self.assertEqual([row["id"] for row in rows], [3, 1, 2])

    def test_list_limit_applies_after_filtering(self):
        self.add("Squat")
        self.add("Squat", "4x80")
        self.add("Squat jump")
        result = self.report("list", "--exercise", "sQUAT", "--limit", 1)
        self.assertEqual([row["id"] for row in result["sessions"]], [2])

    def test_list_default_limit_and_all(self):
        self.csv.write_text("date,exercise,sets\n" + "2026-01-01,Row,5x30\n" * 11, encoding="utf-8")
        self.invoke("import-csv", self.csv)
        self.assertEqual(len(self.report("list")["sessions"]), 10)
        self.assertEqual(len(self.report("list", "--all")["sessions"]), 11)

    def test_date_filters_include_both_bounds(self):
        for day in (6, 7, 13, 14):
            self.add(when=f"2026-12-{day:02d}")
        rows = self.report("list", "--since", "2026-12-07", "--until", "2026-12-13")["sessions"]
        self.assertEqual([row["id"] for row in rows], [3, 2])

    def test_history_tracks_one_exercise_oldest_first(self):
        self.add("Press", "5x60", "2026-12-15")
        self.add("Leg press", "5x100")
        self.add("press", "6x50")
        rows = self.report("history", "PRESS")["sessions"]
        self.assertEqual([(row["id"], row["best_e1rm"]) for row in rows], [(3, "60.00"), (1, "70.00")])
        self.assertIn("5x60", self.invoke("history", "--exercise", "Press"))

    def test_delete_removes_only_that_session_and_never_recycles_id(self):
        self.add()
        self.add()
        self.assertIn("deleted session 2", self.invoke("delete", 2))
        self.assertIn("session 3", self.add())
        self.assertEqual([item["id"] for item in self.data()["sessions"]], [1, 3])

    def test_unknown_id_is_a_non_mutating_business_error(self):
        self.add()
        original = self.db.read_bytes()
        for command in ("show", "delete"):
            with self.subTest(command=command):
                self.assertIn("no session", self.invoke(command, 9, status=1))
        self.assertEqual(self.db.read_bytes(), original)


class ReportTests(IronLogCase):
    def test_prs_can_come_from_three_different_sets(self):
        self.add(sets="1x100,10x85")
        self.add(sets="20x55,20x55", when="2026-12-14")
        records = self.report("pr")["records"]
        self.assertEqual(
            [(row["record"], row["value"], row["set"], row["id"]) for row in records],
            [("max_weight", "100.00", "1x100", 1), ("best_e1rm", "113.33", "10x85", 1),
             ("max_set_volume", "1100.00", "20x55", 2)],
        )

    def test_prs_group_case_insensitively_and_filter_exactly(self):
        self.add("Row", "3x100")
        self.add("ROW", "4x100")
        self.add("Low row", "2x50")
        self.assertEqual(len(self.report("pr")["records"]), 6)
        rows = self.report("pr", "--exercise", "row")["records"]
        self.assertEqual([item["id"] for item in rows], [1, 2, 2])

    def test_record_ties_go_to_earliest_date_even_if_logged_later(self):
        self.add(when="2026-12-08")
        self.add(when="2026-12-01")
        self.assertEqual({item["id"] for item in self.report("pr")["records"]}, {2})

    def test_compare_records_before_display_rounding(self):
        self.add(sets="3x40.001")
        self.add(sets="3x40.002")
        records = self.report("pr")["records"]
        self.assertEqual(records[0]["value"], "40.00")
        self.assertEqual([item["id"] for item in records], [2, 2, 2])

    def test_epley_for_singles_and_repeating_decimals(self):
        self.add(sets="1x100")
        self.add(sets="8x50")
        rows = self.report("history", "Squat")["sessions"]
        self.assertEqual([row["best_e1rm"] for row in rows], ["103.33", "63.33"])

    def test_lb_storage_is_exact_and_can_display_in_lb(self):
        self.add(sets="3x100,2x100.5", unit="lb")
        sets = self.data()["sessions"][0]["sets"]
        self.assertEqual([item["kg"] for item in sets], ["45.359237", "45.586033185"])
        result = self.report("show", 1, "--unit", "lb")
        self.assertEqual(result["unit"], "lb")
        self.assertEqual(result["session"]["sets"], "3x100.00,2x100.50")
        self.assertEqual(result["session"]["volume"], "501.00")

    def test_mixed_units_share_records_and_volume(self):
        self.add(sets="5x100", unit="lb")
        self.add(sets="5x46")
        self.assertEqual(self.report("pr")["records"][0]["id"], 2)
        result = self.report("stats", "--as-of", "2026-12-07", "--weeks", 1)
        self.assertEqual(result["exercises"][0]["volume"], "456.80")
        self.assertEqual(result["weekly"][0]["volume"], "456.80")

    def test_round_half_up_only_after_summing(self):
        self.add(sets="1x1.005,1x1.005,3x.1")
        row = self.report("show", 1)["session"]
        self.assertEqual(row["volume"], "2.31")
        self.assertEqual(self.report("pr")["records"][0]["value"], "1.01")

    def test_stats_all_time_totals_separate_from_week_window(self):
        self.add("Row", "6x50,5x60", "2025-01-01")
        self.add("row", "3x70", "2026-12-15")
        self.add("Squat", "5x100", "2026-12-14")
        result = self.report("stats", "--as-of", "2026-12-15", "--weeks", 1)
        self.assertEqual(result["exercises"], [
            {"exercise": "Row", "sessions": 2, "sets": 3, "reps": 14, "volume": "810.00",
             "best_e1rm": "77.00", "last_date": "2026-12-15"},
            {"exercise": "Squat", "sessions": 1, "sets": 1, "reps": 5, "volume": "500.00",
             "best_e1rm": "116.67", "last_date": "2026-12-14"},
        ])
        self.assertEqual(result["weekly"], [{"week_start": "2026-12-14", "volume": "710.00"}])

    def test_weekly_monday_boundary_includes_empty_weeks(self):
        self.add(sets="3x20", when="2026-12-13")
        self.add(sets="4x20", when="2026-12-14")
        self.add(sets="5x20", when="2026-12-16")
        result = self.report("stats", "--as-of", "2026-12-16", "--weeks", 3)
        self.assertEqual(result["weekly"], [
            {"week_start": "2026-11-30", "volume": "0.00"},
            {"week_start": "2026-12-07", "volume": "60.00"},
            {"week_start": "2026-12-14", "volume": "180.00"},
        ])

    def test_stats_excludes_future_sessions_even_in_same_week(self):
        self.add(sets="2x40", when="2026-12-16")
        self.add(sets="9x90", when="2026-12-17")
        self.add("Row", when="2027-01-01")
        result = self.report("stats", "--as-of", "2026-12-16")
        self.assertEqual(len(result["exercises"]), 1)
        self.assertEqual(result["exercises"][0]["sessions"], 1)
        self.assertEqual(result["weekly"][-1]["volume"], "80.00")

    def test_stats_exercise_filter_and_lb_display_cover_both_sections(self):
        self.add("Row", "3x100", unit="lb")
        self.add("Squat", "2x200")
        result = self.report("stats", "--as-of", "2026-12-08", "--exercise", "ROW", "--unit", "lb")
        self.assertEqual(len(result["exercises"]), 1)
        self.assertEqual(result["exercises"][0]["best_e1rm"], "110.00")
        self.assertEqual(result["weekly"][-1]["volume"], "300.00")

    def test_empty_weekly_report_crosses_year_boundary(self):
        result = self.report("stats", "--as-of", "2027-01-04", "--weeks", 2)
        self.assertEqual(result["exercises"], [])
        self.assertEqual(result["weekly"], [
            {"week_start": "2026-12-28", "volume": "0.00"},
            {"week_start": "2027-01-04", "volume": "0.00"},
        ])


class CsvTests(IronLogCase):
    def test_export_import_round_trip_including_multiline_notes_and_ids(self):
        self.add()
        self.invoke("delete", 1)
        self.invoke(
            "add", "Row, seated", "--date", "2026-12-15", "--sets", "3x100.5,4x90", "--unit", "lb",
            "--rpe", "7.5", "--note", 'Felt "good", café\r\nSecond line',
        )
        self.add("深蹲", "8x60.125")
        self.invoke("export-csv", self.csv)
        self.assertIn('"3x45.586033185,4x40.8233133",kg', self.csv.read_text(encoding="utf-8"))
        copy = self.base / "copy.json"
        self.assertEqual(self.report("import-csv", self.csv, "--db", copy), {"imported": 2})
        self.assertEqual(self.db.read_bytes(), copy.read_bytes())

    def test_import_minimal_header_appends_and_accepts_utf8_bom(self):
        self.add()
        self.csv.write_text("sets,exercise,date\n6x65,Squat,2026-12-08\n", encoding="utf-8-sig")
        self.invoke("import", self.csv)
        self.assertEqual([item["id"] for item in self.data()["sessions"]], [1, 2])
        self.assertEqual(self.report("show", 2)["session"]["volume"], "390.00")

    def test_import_lb_and_blank_ids_follow_explicit_id(self):
        self.csv.write_text(
            "id,date,exercise,sets,unit\n10,2026-12-07,Row,3x100,lb\n,2026-12-08,Row,2x40,kg\n",
            encoding="utf-8",
        )
        self.invoke("import-csv", self.csv)
        self.assertEqual(self.data()["next_id"], 12)
        self.assertEqual(self.data()["sessions"][0]["sets"][0]["kg"], "45.359237")

    def test_bad_later_csv_row_preserves_existing_database_byte_for_byte(self):
        self.add()
        original = self.db.read_bytes()
        for bad in ("2026-02-29,Row,5x60,kg,5", "2026-01-01,,5x60,kg,5", "2026-01-01,Row,0x60,kg,5",
                    "2026-01-01,Row,3x0,kg,5", "2026-01-01,Row,3x60,oz,5", "2026-01-01,Row,3x60,kg,11",
                    "2026-01-01,Row,5x60,kg", "2026-01-01,Row,5x60,kg,5,extra"):
            with self.subTest(bad=bad):
                self.csv.write_text(
                    f"date,exercise,sets,unit,rpe\n2026-01-01,Row,4x30,kg,7\n{bad}\n", encoding="utf-8",
                )
                self.assertIn("line 3", self.invoke("import-csv", self.csv, status=1))
                self.assertEqual(self.db.read_bytes(), original)

    def test_bad_csv_headers_never_create_database(self):
        for header in ("", "exercise,date", "date,exercise,sets,sets", "date,exercise,sets,unknown"):
            with self.subTest(header=header):
                self.csv.write_text(header + "\n", encoding="utf-8")
                self.assertIn("header", self.invoke("import-csv", self.csv, status=1))
                self.assertFalse(self.db.exists())

    def test_malformed_quoting_after_valid_row_aborts_import(self):
        self.csv.write_text('date,exercise,sets\n2026-12-07,Row,5x30\n2026-12-08,"Row,5x30\n', encoding="utf-8")
        self.invoke("import-csv", self.csv, status=1)
        self.assertFalse(self.db.exists())

    def test_duplicate_ids_in_csv_or_database_reject_whole_batch(self):
        self.add()
        original = self.db.read_bytes()
        for duplicate in (1, 2):
            with self.subTest(duplicate=duplicate):
                self.csv.write_text(
                    f"id,date,exercise,sets\n2,2026-12-07,Row,3x40\n{duplicate},2026-12-08,Row,2x40\n",
                    encoding="utf-8",
                )
                self.assertIn("duplicate", self.invoke("import-csv", self.csv, status=1))
                self.assertEqual(self.db.read_bytes(), original)

    def test_export_requires_force_to_replace_csv(self):
        self.add()
        self.csv.write_bytes(b"keep me")
        self.assertIn("--force", self.invoke("export", self.csv, status=1))
        self.assertEqual(self.csv.read_bytes(), b"keep me")
        self.invoke("export-csv", self.csv, "--force")
        self.assertTrue(self.csv.read_bytes().startswith(b"id,date,exercise,sets,unit,rpe,note"))

    def test_force_cannot_export_over_source_or_symlink(self):
        self.add()
        original = self.db.read_bytes()
        self.invoke("export-csv", self.db, "--force", status=1)
        self.csv.symlink_to(self.db)
        self.invoke("export-csv", self.csv, "--force", status=1)
        self.assertTrue(self.csv.is_symlink())
        self.assertEqual(self.db.read_bytes(), original)


class StorageTests(IronLogCase):
    def test_unreadable_json_is_not_repaired_by_any_write_command(self):
        self.csv.write_text("date,exercise,sets\n2026-12-07,Row,5x50\n", encoding="utf-8")
        for corrupt in (b"", b"{not JSON", b"\xff\xfe"):
            self.db.write_bytes(corrupt)
            for args in (("list",), ("add", "Row", "--sets", "5x40"), ("import-csv", self.csv),
                         ("delete", 1), ("sample", "--force")):
                with self.subTest(corrupt=corrupt, args=args):
                    self.assertIn("invalid database", self.invoke(*args, status=1))
                    self.assertEqual(self.db.read_bytes(), corrupt)

    def test_invalid_structure_or_version_is_not_overwritten(self):
        for data in ([], {}, {"version": 2, "next_id": 1, "sessions": []},
                     {"version": True, "next_id": 1, "sessions": []},
                     {"version": 1, "next_id": 0, "sessions": []},
                     {"version": 1, "next_id": 1, "sessions": {}},
                     {"version": 1, "next_id": 2, "sessions": [{"id": 1}]}):
            with self.subTest(data=data):
                original = json.dumps(data).encode()
                self.db.write_bytes(original)
                self.assertIn("invalid database", self.invoke("add", "Row", "--sets", "5x40", status=1))
                self.assertEqual(self.db.read_bytes(), original)

    def test_duplicate_json_keys_are_rejected(self):
        original = b'{"version":1,"next_id":1,"sessions":[{}],"sessions":[]}'
        self.db.write_bytes(original)
        self.assertIn("duplicate JSON key", self.invoke("list", status=1))
        self.assertEqual(self.db.read_bytes(), original)

    def test_stored_session_fields_are_validated_before_delete(self):
        self.add()
        snapshot = self.data()
        session = snapshot["sessions"][0]
        for field, value in (
            ("date", "2026-02-29"), ("exercise", "  "), ("id", True), ("note", []), ("rpe", "11"),
            ("sets", []), ("sets", [{"reps": True, "kg": "12"}]), ("sets", [{"reps": 5, "kg": 12.5}]),
            ("sets", [{"reps": 5, "kg": "NaN"}]), ("sets", [{"reps": 0, "kg": "20"}]), ("extra", "data"),
        ):
            with self.subTest(field=field, value=value):
                snapshot["sessions"] = [{**session, field: value}]
                original = json.dumps(snapshot).encode()
                self.db.write_bytes(original)
                self.assertIn("invalid database", self.invoke("delete", 1, status=1))
                self.assertEqual(self.db.read_bytes(), original)

    def test_duplicate_session_ids_and_stale_counter_are_not_repaired(self):
        self.add()
        snapshot = self.data()
        for broken in ({**snapshot, "sessions": snapshot["sessions"] * 2}, {**snapshot, "next_id": 1}):
            with self.subTest(broken=broken):
                original = json.dumps(broken).encode()
                self.db.write_bytes(original)
                self.assertIn("invalid database", self.invoke("sample", "--force", status=1))
                self.assertEqual(self.db.read_bytes(), original)

    def test_replace_failure_keeps_original_and_cleans_same_directory_temp(self):
        self.add()
        original = self.db.read_bytes()
        with patch("ironlog.storage.os.replace", side_effect=OSError("replace failed")) as replace:
            self.assertIn("replace failed", self.invoke("delete", 1, status=1))
        source, destination = replace.call_args.args
        self.assertEqual(source.parent, self.db.parent)
        self.assertNotEqual(source, destination)
        self.assertEqual(destination, self.db)
        self.assertEqual(self.db.read_bytes(), original)
        self.assertEqual(list(self.base.iterdir()), [self.db])

    def test_failed_flush_cleans_temp_and_preserves_export_destination(self):
        self.add()
        self.csv.write_bytes(b"old CSV")
        with patch("ironlog.storage.os.fsync", side_effect=OSError("disk full")):
            self.assertIn("disk full", self.invoke("export-csv", self.csv, "--force", status=1))
        self.assertEqual(self.csv.read_bytes(), b"old CSV")
        self.assertEqual(set(self.base.iterdir()), {self.csv, self.db})

    def test_sample_guard_force_and_reproducibility(self):
        self.add("My own workout")
        original = self.db.read_bytes()
        self.assertIn("--force", self.invoke("sample", status=1))
        self.assertEqual(self.db.read_bytes(), original)
        self.invoke("sample", "--force")
        sample = self.db.read_bytes()
        self.assertNotIn(b"My own workout", sample)
        self.assertEqual(len(self.data()["sessions"]), 5)
        self.invoke("sample", "--force")
        self.assertEqual(self.db.read_bytes(), sample)

    def test_sample_explicit_path_does_not_touch_selected_db(self):
        self.add()
        original = self.db.read_bytes()
        sample = self.base / "sample.json"
        self.invoke("sample", sample)
        self.assertEqual(self.db.read_bytes(), original)
        self.assertEqual(len(self.report("list", "--db", sample)["sessions"]), 5)

    def test_dangling_db_symlink_is_not_replaced(self):
        self.db.symlink_to(self.base / "missing.json")
        self.invoke("sample", "--force", status=1)
        self.assertTrue(self.db.is_symlink())


class ValidationTests(IronLogCase):
    def test_missing_required_arguments_and_unknown_command_exit_two(self):
        for arguments in ((), ("unknown",), ("add", "Row"), ("add", "--sets", "5x50"), ("history",),
                          ("show", "0"), ("delete", "abc"), ("sample", "--for")):
            with self.subTest(arguments=arguments):
                self.invoke(*arguments, status=2)
        self.assertFalse(self.db.exists())

    def test_sets_require_positive_integer_reps_and_positive_decimal_weight(self):
        for sets in ("", "5", "x20", "5x", "0x50", "-3x50", "1.5x50", "3x0", "3x-1", "2xNaN",
                     "1xInfinity", "1x1e9", "3x10,", "3x20,,1x40", "4x50,5x0"):
            with self.subTest(sets=sets):
                self.invoke("add", "Row", "--sets", sets, status=2)
        self.assertFalse(self.db.exists())

    def test_rejects_blank_exercise_and_unrecognized_units(self):
        self.invoke("add", "   ", "--sets", "1x1", status=2)
        self.invoke("list", "--exercise", "", status=2)
        self.invoke("add", "Row", "--sets", "1x1", "--unit", "oz", status=2)
        self.assertFalse(self.db.exists())

    def test_strict_dates_and_reversed_filters_are_syntax_errors(self):
        for invalid in ("2026-02-29", "20261207", "2026-1-1", "2026-W50-1", "yesterday"):
            with self.subTest(invalid=invalid):
                self.invoke("add", "Row", "--sets", "3x40", "--date", invalid, status=2)
        self.invoke("list", "--since", "2026-12-08", "--until", "2026-12-07", status=2)
        self.invoke("stats", "--as-of", "2026-13-01", status=2)
        self.assertFalse(self.db.exists())

    def test_rpe_range_is_inclusive_and_finite(self):
        for invalid in ("0", "0.9", "10.001", "NaN", "Infinity", ""):
            with self.subTest(invalid=invalid):
                self.invoke("add", "Row", "--sets", "5x40", "--rpe", invalid, status=2)
        for valid in ("1", "10"):
            self.invoke("add", "Row", "--sets", "5x40", "--rpe", valid, "--date", "2026-12-07")
        self.assertEqual([item["rpe"] for item in self.data()["sessions"]], ["1", "10"])

    def test_weeks_and_limits_must_be_positive_and_calendar_valid(self):
        self.invoke("stats", "--weeks", 0, status=2)
        self.invoke("stats", "--weeks", 2, "--as-of", "0001-01-01", status=2)
        self.invoke("list", "--limit", -1, status=2)
        self.invoke("list", "--limit", 2, "--all", status=2)
