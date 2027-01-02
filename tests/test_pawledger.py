"""PawLedger calendar, household workflow and persistence tests."""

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

from pawledger.cli import main, sample_database
from pawledger.models import (Dose, Medication, Pet, Task, Visit, Weight, clock, decimal, number,
                              parse_date, positive_int, quantity, weekdays)
from pawledger.storage import CSV_FIELDS, SECTIONS, Database, load_database, write_database


TODAY = date(2027, 1, 2)


def day(offset):
    return TODAY + timedelta(days=offset)


class CalendarTests(unittest.TestCase):
    def setUp(self):
        self.med = Medication(2, 1, "Chew", 500, "tablet", TODAY)

    def test_dates_require_canonical_iso_and_real_calendar_days(self):
        self.assertEqual(parse_date("2024-02-29"), date(2024, 2, 29))
        for value in ("2023-02-29", "20250101", "2027-1-2", "2026-W02-2", " 2027-01-02", "", True, None):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "YYYY-MM-DD"):
                parse_date(value)

    def test_clock_is_strict(self):
        for value in ("00:00", "12:30", "23:59"):
            self.assertEqual(clock(value), value)
        for value in ("8:00", "23:60", "24:00", "16:00:00", "00:０0", "", " 02:12", None):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "HH:MM"):
                clock(value)

    def test_unsigned_integers(self):
        self.assertEqual(number("0"), 0)
        self.assertEqual(positive_int("21"), 21)
        for value in ("0", "1.0", "-1", "+1", "２", " 3", "1_2", 5):
            with self.subTest(value=value), self.assertRaises(ValueError):
                positive_int(value)

    def test_exact_quantities_and_currency(self):
        for value in ("0", "0.001", "1.25", "9007199254740993.111"):
            self.assertEqual(decimal(quantity(value)), value)
        self.assertEqual(quantity("14.10", 2), 1410)
        self.assertEqual(decimal(-20), "-0.02")
        self.assertIsNone(decimal(None))

    def test_quantities_reject_signs_non_finite_or_excess_precision(self):
        for value in ("-0", "nan", "1e3", "5.", "0.0001", "1_000", "-2", "", "１", 0.1):
            with self.subTest(value=value), self.assertRaises(ValueError):
                quantity(value)
        with self.assertRaises(ValueError):
            quantity("0.009", 2)

    def test_daily_dates_clip_both_ends_inclusive(self):
        med = replace(self.med, end=day(2))
        self.assertEqual(list(med.dates(day(-5), day(8))), [TODAY, day(1), day(2)])
        self.assertEqual(list(med.dates(day(3))), [])
        self.assertEqual(list(med.dates(day(-1), day(-1))), [])

    def test_every_n_days_across_year_boundary_does_not_restart_at_query_start(self):
        med = replace(self.med, start=date(2026, 12, 28), schedule="every", interval=3)
        self.assertEqual(list(med.dates(date(2026, 12, 30), day(4))),
                         [date(2026, 12, 31), date(2027, 1, 3), date(2027, 1, 6)])

    def test_every_n_days_across_leap_day_and_short_month(self):
        med = replace(self.med, start=date(2024, 1, 31), schedule="every", interval=29)
        self.assertEqual(list(med.dates(med.start, date(2024, 4, 1))),
                         [med.start, date(2024, 2, 29), date(2024, 3, 29)])

    def test_weekdays_sort_reject_duplicates_and_wrap(self):
        self.assertEqual(weekdays("SUN,Mon,fri"), "mon,fri,sun")
        med = replace(self.med, schedule="weekdays", weekdays="mon,fri,sun")
        self.assertEqual(list(med.dates(TODAY, day(8))), [day(1), day(2), day(6), day(8)])
        for value in ("sat,SAT", "sun,", "mon, fri", "", "thurs"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                weekdays(value)

    def test_monthly_clamps_without_drifting(self):
        med = replace(self.med, schedule="monthly", day=31, start=date(2023, 12, 31))
        self.assertEqual(list(med.dates(med.start, date(2024, 5, 31))),
                         [med.start, date(2024, 1, 31), date(2024, 2, 29), date(2024, 3, 31),
                          date(2024, 4, 30), date(2024, 5, 31)])
        self.assertEqual(next(med.dates(date(2100, 2, 1))), date(2100, 2, 28))

    def test_monthly_begins_after_missed_day_and_honors_end(self):
        med = replace(self.med, schedule="monthly", day=1, end=date(2027, 3, 1))
        self.assertEqual(list(med.dates(TODAY)), [date(2027, 2, 1), date(2027, 3, 1)])
        self.assertEqual(list(replace(med, end=date(2027, 1, 31)).dates(TODAY)), [])

    def test_as_needed_has_no_scheduled_slots(self):
        med = replace(self.med, schedule="as-needed", slots=3)
        self.assertEqual(list(med.dates(TODAY)), [])
        med.check_date(day(10))
        with self.assertRaises(ValueError):
            replace(med, times="01:00,08:00,18:00")

    def test_date_max_yields_last_slot_without_overflow(self):
        self.assertEqual(list(self.med.dates(date.max)), [date.max])
        for rule in ({"schedule": "monthly", "day": 1}, {"schedule": "weekdays", "weekdays": "mon"}):
            self.assertEqual(list(replace(self.med, **rule).dates(date.max)), [])

    def test_invalid_schedule_combinations(self):
        for change in ({"schedule": "daily", "interval": 2}, {"schedule": "every"}, {"schedule": "other"},
                       {"interval": 0}, {"schedule": "monthly", "day": 32}, {"schedule": "weekdays"},
                       {"slots": 7}, {"slots": 0}, {"slots": 2, "times": "10:00"}, {"end": day(-1)},
                       {"slots": 2, "times": "12:00,09:00"}, {"slots": 2, "times": "12:00,12:00"},
                       {"pauses": (TODAY, TODAY)}, {"threshold_milli": 100}, {"supply_milli": -1}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                replace(self.med, **change)

    def test_strict_record_types_and_text(self):
        pet = Pet(1, "Tess", notes="雪\r\n\tA")
        for change in ({"id": True}, {"name": " "}, {"name": "dog\ncat"}, {"notes": "ab\0"},
                       {"sex": 1}, {"birthdate": datetime.now()}, {"archived": 0}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                replace(pet, **change)
        for model, arguments in ((Weight, (1, 1, TODAY, False)), (Dose, (1, 1, 2, TODAY, 1, "unknown")),
                                 (Visit, (1, 1, TODAY, "")), (Task, (1, 1, "food", TODAY, 1, "mon"))):
            with self.subTest(model=model), self.assertRaises(ValueError):
                model(*arguments)

    def test_pauses_skip_scheduled_days_without_shifting_anchor(self):
        med = replace(self.med, schedule="every", interval=3).toggle(False, day(2))
        self.assertEqual(list(med.dates(TODAY)), [TODAY])
        resumed = med.toggle(True, day(5)).toggle(False, day(8)).toggle(True, day(10))
        self.assertEqual(list(resumed.dates(TODAY, day(13))), [TODAY, day(6), day(12)])
        self.assertEqual(med.toggle(True, day(2)).pauses, ())


class PawLedgerCase(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.base = Path(sandbox.name)
        self.db = self.base / "pets.json"
        self.copy = self.base / "copy.json"
        self.csv = self.base / "pets.csv"

    def call(self, *arguments, status=0, db=None, today=TODAY):
        output, errors = io.StringIO(), io.StringIO()
        argv = ["--db", str(db or self.db), "--today", str(today), *map(str, arguments)]
        with redirect_stdout(output), redirect_stderr(errors):
            try:
                result = main(argv)
            except SystemExit as error:
                result = error.code
        self.assertEqual(result, status, output.getvalue() + errors.getvalue())
        if status:
            self.assertIn("pawledger", errors.getvalue())
            self.assertNotIn("Traceback", errors.getvalue())
        else:
            self.assertEqual(errors.getvalue(), "")
        return output.getvalue(), errors.getvalue()

    def invoke(self, *arguments, **options):
        return self.call(*arguments, **options)[0]

    def report(self, *arguments, **options):
        return json.loads(self.invoke("--json", *arguments, **options))

    def unchanged(self, *arguments, status=1, **options):
        path = options.get("db", self.db)
        before = path.read_bytes() if path.exists() else None
        output, error = self.call(*arguments, status=status, **options)
        self.assertEqual(output, "")
        self.assertEqual(path.read_bytes() if path.exists() else None, before)
        return error

    def data(self):
        return json.loads(self.db.read_text(encoding="utf-8"))

    def med(self, *args, pet="Pip", name="Chew", dose="0.5", **kwargs):
        return self.report("med", pet, name, "--dose", dose, "--unit", "tablet", *args, **kwargs)["medication"]


class PetTests(PawLedgerCase):
    def test_missing_file_is_empty_and_reads_never_create_it(self):
        for command, key in (("list", "pets"), ("meds", "medications"), ("agenda", "doses"), ("history", "history")):
            self.assertEqual(self.report(command)[key], [])
            self.assertIn("No matching records.", self.invoke(command))
        self.assertEqual(self.report("stats")["pets"], 0)
        self.assertFalse(self.db.exists())

    def test_global_options_before_after_and_mixed(self):
        result = self.invoke("add", " Pip ", "--db", self.copy, "--json", "--birthdate", TODAY)
        self.assertEqual(json.loads(result)["pet"]["name"], "Pip")
        listing = self.report("pets", "--today", "2028-01-02", db=self.copy)
        self.assertEqual(listing["pets"][0]["age"], 1)
        self.assertEqual(listing["as_of"], "2028-01-02")
        self.assertFalse(self.db.exists())

    def test_edit_rename_retains_links_baseline_and_clears_optional_fields(self):
        self.invoke("add", "Pip", "--species", "dog", "--breed", "mix", "--sex", "female", "--microchip", "001",
                    "--vet", "Dr Lee", "--phone", "555 0100", "--notes", "quiet", "--allergies", "pollen",
                    "--weight", "8.125", "--birthdate", "2020-01-03")
        self.med()
        self.invoke("dose", "pip", "chew")
        self.assertEqual(self.report("list")["pets"][0]["age"], 6)
        self.invoke("edit", "PIP", "--name", "Sunny", "--birthdate", "", "--notes", "")
        details = self.report("show", "sunny")
        self.assertIsNone(details["pet"]["age"])
        self.assertEqual(details["pet"]["notes"], "")
        self.assertEqual(details["pet"]["microchip"], "001")
        self.assertEqual(details["recent_doses"][0]["pet"], "Sunny")
        self.assertEqual(details["trend"]["latest_kg"], "8.125")
        for value in ("pollen", "Dr Lee", "555 0100", "Chew"):
            self.assertIn(value, self.invoke("show", "Sunny"))

    def test_casefolded_pet_names_unique_including_archives(self):
        self.invoke("add", "Straße")
        self.invoke("archive", "STRASSE")
        self.assertIn("duplicate pet", self.unchanged("add", " strasse "))
        self.invoke("add", "Tess")
        self.unchanged("edit", "Tess", "--name", "straße")

    def test_archive_hides_active_views_but_keeps_history(self):
        self.invoke("sample")
        self.invoke("archive", "Maple")
        self.assertEqual(self.report("stats")["pets"], 1)
        self.assertEqual(self.report("stats", "--all")["pets"], 2)
        for command in ("list", "agenda", "adherence", "meds"):
            self.assertNotIn("Maple", self.invoke(command))
            self.assertIn("Maple", self.invoke(command, "--all"))
        self.assertEqual(len(self.report("history", "--pet", "Maple")["history"]), 2)
        self.assertTrue(self.report("show", "Maple")["pet"]["archived"])
        self.invoke("unarchive", "Maple")
        self.assertEqual(self.report("stats")["pets"], 2)

    def test_remove_requires_confirmation_cascades_and_preserves_counter(self):
        self.invoke("sample")
        self.unchanged("remove", "Maple", status=2)
        before = self.data()
        self.invoke("remove", "Maple", "--yes")
        after = self.data()
        for section in SECTIONS.values():
            self.assertEqual(after[section], [row for row in before[section] if row.get("pet_id", row["id"]) == 2])
        self.invoke("remove", "Fig", "--yes")
        self.assertTrue(all(not self.data()[section] for section in SECTIONS.values()))
        self.assertEqual(self.report("add", "Pip")["pet"]["id"], before["next_id"])

    def test_invalid_pet_inputs_and_unknown_references(self):
        self.unchanged("add", "   ", status=2)
        self.unchanged("add", "Pip", "--birthdate", day(1))
        self.unchanged("add", "Pip", "--birthdate", "2025-02-29", status=2)
        self.unchanged("add", "Pip", "--weight", 0)
        self.invoke("add", "Pip")
        self.unchanged("edit", "pip")
        for command, subject in ((["show", "none"], "pet"), (["dose", "Pip", "X"], "medication"),
                                 (["done", "Pip", "X"], "task"), (["visit-status", 40, "done"], "visit"),
                                 (["undo-dose", 30], "dose"), (["history", "--med", "none"], "medication")):
            self.assertIn(f"unknown {subject}", self.unchanged(*command))

    def test_sample_refuses_nonempty_unless_forced_and_uses_supplied_path(self):
        self.invoke("sample", self.copy)
        self.assertFalse(self.db.exists())
        self.assertEqual(len(self.report("list", db=self.copy)["pets"]), 2)
        self.invoke("add", "Pip")
        self.assertIn("--force", self.unchanged("sample"))
        self.invoke("sample", "--force")
        self.assertEqual(self.db.read_bytes(), self.copy.read_bytes())
        self.unchanged("sample", "--force", today=date.max)

    def test_sample_month_end_preventive_has_a_real_previous_application(self):
        today = date(2024, 3, 31)
        self.invoke("sample", today=today)
        history = self.report("history", "--med", "Flea preventive", today=today)["history"]
        self.assertEqual(history[0]["date"], "2024-02-29")
        result = self.report("adherence", "--pet", "Fig", "--days", 35, today=today)["overall"]
        self.assertEqual((result["given"], result["missed"], result["pending"]), (1, 0, 1))

    def test_search_all_record_types_case_insensitive(self):
        self.invoke("add", "Pip", "--allergies", "OAK")
        self.med("--instructions", "not near oak")
        self.invoke("dose", "Pip", "Chew", "--note", "oak")
        self.invoke("task", "Pip", "Oak walk", "--interval", 1)
        self.invoke("done", "Pip", "Oak walk", "--note", "oak")
        self.invoke("visit", "Pip", TODAY, "--reason", "check", "--clinic", "oak")
        self.invoke("weight", "Pip", 5, "--note", "Oak")
        self.invoke("archive", "Pip")
        matches = self.report("search", "oAk")["matches"]
        self.assertEqual({row["type"] for row in matches}, set(SECTIONS))
        self.assertIn("allergies: OAK", self.invoke("search", "oak"))


class MedicationTests(PawLedgerCase):
    def setUp(self):
        super().setUp()
        self.invoke("add", "Pip")

    def dose(self, *args, **kwargs):
        return self.report("dose", "Pip", "Chew", *args, **kwargs)

    def test_rules_inferred_custom_units_and_med_names_scoped_by_pet(self):
        self.assertEqual(self.med()["schedule"], "daily")
        self.assertEqual(self.med("--interval", 3, name="A")["schedule"], "every")
        self.assertEqual(self.med("--weekdays", "fri,MON", name="B")["weekdays"], "mon,fri")
        self.assertEqual(self.med("--day", 31, name="C")["schedule"], "monthly")
        self.unchanged("med", "Pip", "chew", "--dose", 1, "--unit", "ml")
        self.invoke("add", "Pat")
        self.invoke("med", "Pat", "CHEW", "--dose", 2, "--unit", "spray pump")
        self.assertIn("2 spray pump", self.invoke("meds", "Pat"))

    def test_invalid_med_options_no_write(self):
        for options, code in ((["--schedule", "every"], 1), (["--schedule", "daily", "--day", 1], 1),
                              (["--schedule", "sometimes"], 2), (["--interval", 0], 2), (["--day", 32], 1),
                              (["--weekdays", "fri,fri"], 2), (["--end", day(-1)], 1), (["--course", 0], 2),
                              (["--times-per-day", 7], 1), (["--times", "8:00"], 2), (["--threshold", 1], 1),
                              (["--supply", "1e-2"], 2), (["--supply", -1], 2), (["--threshold", -1], 2),
                              (["--times-per-day", 2, "--times", "07:00"], 1), (["--times", ""], 2)):
            with self.subTest(options=options):
                self.unchanged("med", "Pip", "X", "--dose", 1, "--unit", "drops", *options, status=code)
        self.unchanged("med", "Pip", "X", "--dose", 0, "--unit", "drops")

    def test_multiple_slots_require_explicit_valid_slot(self):
        self.med("--times", "06:00,12:00,18:00")
        self.assertIn("--slot", self.unchanged("dose", "Pip", "Chew"))
        self.unchanged("dose", "Pip", "Chew", "--slot", 4)
        self.unchanged("dose", "Pip", "Chew", "--slot", 0, status=2)
        self.dose("--slot", 2)
        self.dose("--slot", 1)
        slots = self.report("agenda")["doses"]
        self.assertEqual([(row["slot"], row["status"]) for row in slots], [(1, "given"), (2, "given"), (3, "pending")])

    def test_double_dose_refused_and_warning_identifies_previous_giver(self):
        self.med("--supply", 3)
        self.dose("--who", "Jo", "--time", "08:01")
        error = self.unchanged("dose", "PIP", "chew", "--status", "late")
        for text in ("double dose", "Jo", "08:01", "--force", "slot 1", "Pip", "Chew"):
            self.assertIn(text, error)
        before = self.db.read_bytes()
        result = self.dose(status=1)
        self.assertIn("double dose", result["warnings"][0])
        self.assertEqual(self.db.read_bytes(), before)

    def test_force_keeps_both_administrations_but_only_one_scheduled_slot(self):
        self.med("--supply", 1)
        first = self.dose("--status", "late")["dose"]
        result = self.dose("--force")
        self.assertTrue(result["dose"]["forced"])
        self.assertEqual(len(result["warnings"]), 2)
        self.assertEqual(result["medication"]["supply"], "0")
        self.assertEqual(self.report("adherence")["overall"]["given"], 1)
        self.assertEqual(self.report("stats")["doses_this_month"], 2)
        self.invoke("undo-dose", first["id"])
        self.assertEqual(self.report("agenda")["doses"][0]["status"], "given")
        self.unchanged("dose", "Pip", "Chew")

    def test_skip_requires_reason_does_not_debit_or_block_given(self):
        self.med("--supply", 2)
        self.unchanged("dose", "Pip", "Chew", "--status", "skipped")
        self.unchanged("dose", "Pip", "Chew", "--reason", "sick")
        skip = self.dose("--status", "skipped", "--reason", "sick", "--who", "Pat")
        self.assertEqual(skip["medication"]["supply"], "2")
        self.assertEqual(self.report("agenda")["doses"][0]["reason"], "sick")
        given = self.dose("--who", "Jo")
        self.assertFalse(given["warnings"])
        self.assertEqual(self.report("adherence")["overall"]["skipped"], 0)
        self.unchanged("dose", "Pip", "Chew", "--status", "skipped", "--reason", "forgot")
        self.invoke("undo-dose", given["dose"]["id"])
        self.assertEqual(self.report("agenda")["doses"][0]["status"], "skipped")
        self.invoke("undo-dose", skip["dose"]["id"])
        self.assertEqual(self.report("meds")["medications"][0]["supply"], "2")

    def test_agenda_exposes_repeated_administrations_until_undone(self):
        self.med()
        self.dose("--who", "Sam")
        second = self.dose("--who", "Lee", "--force")["dose"]
        slot = self.report("agenda")["doses"][0]
        self.assertEqual((slot["who"], slot["administrations"]), ("Sam", 2))
        self.assertIn("WARNING: 2 administrations", self.invoke("agenda"))
        self.invoke("undo-dose", second["id"])
        self.assertNotIn("WARNING", self.invoke("agenda"))

    def test_fractional_debits_exact_threshold_and_empty_warnings(self):
        self.med("--start", day(-2), "--supply", "0.3", "--threshold", "0.1", dose="0.1")
        first = self.dose("--date", day(-2))
        self.assertEqual(first["medication"]["supply"], "0.2")
        self.assertFalse(first["warnings"])
        low = self.dose("--date", day(-1))
        self.assertIn("low supply", low["warnings"][0])
        self.assertEqual(self.report("agenda")["refills"][0]["supply_milli"], 100)
        self.assertIn("out of supply", self.invoke("dose", "Pip", "Chew"))
        self.assertEqual(self.report("meds")["medications"][0]["supply_status"], "out")
        self.assertIn("REFILL", self.invoke("agenda"))

    def test_undo_restores_actual_debit_even_after_partial_stock_and_refill(self):
        self.med("--supply", "0.125")
        entry = self.dose()["dose"]
        self.assertEqual(entry["debited_milli"], 125)
        empty = self.dose("--force")["dose"]
        self.assertEqual(empty["debited_milli"], 0)
        self.invoke("refill", "Pip", "Chew", "1.1")
        self.invoke("undo-dose", empty["id"])
        restored = self.report("undo-dose", entry["id"])
        self.assertEqual(restored["medication"]["supply"], "1.225")
        self.unchanged("undo-dose", entry["id"])
        self.unchanged("refill", "Pip", "Chew", 0)

    def test_untracked_supply_has_no_alert_and_cannot_be_refilled(self):
        self.med()
        entry = self.dose()
        self.assertIsNone(entry["medication"]["supply"])
        self.assertEqual(entry["warnings"], [])
        self.assertEqual(self.report("agenda")["refills"], [])
        self.unchanged("refill", "Pip", "Chew", 5)

    def test_backdate_course_inclusive_and_reject_off_days_or_future(self):
        med = self.med("--start", day(-5), "--interval", 2, "--course", 5)
        self.assertEqual(med["end"], str(day(-1)))
        self.assertFalse(med["active"])
        self.dose("--date", day(-1))
        self.dose("--date", day(-5))
        for offset, message in ((-6, "start"), (-4, "scheduled"), (0, "ended"), (1, "future")):
            self.assertIn(message, self.unchanged("dose", "Pip", "Chew", "--date", day(offset), "--force"))
        self.assertEqual(self.report("agenda")["doses"], [])
        self.assertEqual(self.report("adherence")["overall"]["missed"], 1)

    def test_as_needed_log_only_still_tracks_stock_and_duplicate_slots(self):
        self.med("--schedule", "as-needed", "--supply", 1, "--times-per-day", 2)
        self.dose("--slot", 1)
        self.unchanged("dose", "Pip", "Chew", "--slot", 1)
        self.dose("--slot", 2)
        self.assertEqual(self.report("adherence")["medications"], [])
        self.assertEqual(self.report("agenda")["doses"], [])
        self.assertEqual(len(self.report("agenda")["refills"]), 1)
        self.assertIsNone(self.report("list")["pets"][0]["next_dose"])

    def test_disable_hides_refill_rejects_logs_preserves_previous_adherence(self):
        self.med("--start", day(-1), "--supply", 0)
        self.dose("--date", day(-1))
        self.invoke("disable", "Pip", "Chew")
        self.assertIn("disabled", self.unchanged("dose", "Pip", "Chew"))
        self.assertEqual(self.report("stats")["active_meds"], 0)
        self.assertFalse(self.report("agenda")["refills"])
        self.assertFalse(self.report("agenda", "--days", 10)["doses"])
        self.invoke("enable", "Pip", "Chew", today=day(3))
        self.unchanged("dose", "Pip", "Chew", "--date", day(1), today=day(3))
        summary = self.report("adherence", today=day(3))["overall"]
        self.assertEqual((summary["scheduled"], summary["given"], summary["missed"]), (2, 1, 0))

    def test_disable_after_partial_day_preserves_logged_slot_and_same_day_resume(self):
        self.med("--times-per-day", 2)
        self.dose("--slot", 1)
        self.invoke("disable", "Pip", "Chew")
        self.assertEqual(self.report("adherence")["overall"]["scheduled"], 1)
        self.invoke("enable", "Pip", "Chew")
        self.assertEqual(self.report("adherence")["overall"]["scheduled"], 2)
        self.assertEqual(self.data()["medications"][0]["pauses"], [])

    def test_double_dose_key_includes_med_pet_date_and_slot(self):
        self.med("--times-per-day", 2, "--start", day(-1))
        self.med(name="Liquid")
        self.invoke("add", "Pat")
        self.med(pet="Pat")
        self.dose("--slot", 1)
        self.dose("--slot", 1, "--date", day(-1))
        self.dose("--slot", 2)
        self.invoke("dose", "Pat", "Chew")
        self.invoke("dose", "Pip", "Liquid")
        self.assertEqual(len(self.report("history")["history"]), 5)

    def test_bad_status_and_time_rejected(self):
        self.med()
        for flag, value in (("--status", "missed"), ("--time", "22:61"), ("--date", "2027-02-31")):
            self.unchanged("dose", "Pip", "Chew", flag, value, status=2)


class ReportTests(PawLedgerCase):
    def setUp(self):
        super().setUp()
        self.invoke("add", "Pip")

    def test_agenda_today_through_n_days_slots_and_course_end(self):
        self.med("--times", "10:00,22:00", "--course", 2)
        self.med("--times", "09:00", "--start", day(1), name="Other")
        self.invoke("dose", "Pip", "Chew", "--slot", 1, "--who", "Ben", "--note", "in food")
        self.assertEqual(len(self.report("agenda")["doses"]), 2)
        rows = self.report("agenda", "--days", 2)["doses"]
        self.assertEqual([row["scheduled_time"] for row in rows],
                         ["10:00", "22:00", "09:00", "10:00", "22:00", "09:00"])
        self.assertEqual(rows[0]["who"], "Ben")
        self.assertEqual(rows[0]["note"], "in food")
        self.assertEqual(rows[-1]["date"], str(day(2)))

    def test_adherence_past_unlogged_is_missed_today_is_pending(self):
        self.med("--start", day(-5), "--times-per-day", 2)
        self.invoke("dose", "Pip", "Chew", "--slot", 1, "--date", day(-2))
        self.invoke("dose", "Pip", "Chew", "--slot", 2, "--date", day(-1), "--status", "skipped", "--reason", "sick")
        stats = self.report("adherence", "--days", 3)
        self.assertEqual(stats["from"], str(day(-2)))
        self.assertEqual(stats["overall"], {"scheduled": 6, "given": 1, "skipped": 1, "missed": 2, "pending": 2,
                                            "late": 0, "on_time": 0, "timed": 0, "on_time_pct": None, "streak": 0})
        past = self.report("adherence", "--to", day(-1), "--days", 1)["overall"]
        self.assertEqual((past["scheduled"], past["pending"], past["missed"]), (2, 0, 1))

    def test_on_time_rate_only_timed_slots_explicit_and_automatic_lateness(self):
        self.med("--times", "08:00,12:00,16:00,20:00")
        for slot, args in enumerate((("--time", "08:00"), ("--time", "12:01"),
                                     ("--time", "15:00", "--status", "late"), ()), 1):
            self.invoke("dose", "Pip", "Chew", "--slot", slot, *args)
        summary = self.report("adherence")["overall"]
        self.assertEqual([summary[key] for key in ("given", "timed", "on_time", "late", "on_time_pct")],
                         [4, 3, 1, 2, 33.33])
        self.assertEqual(summary["streak"], 1)
        self.assertIn("33.33%", self.invoke("adherence"))

    def test_streak_skips_gap_days_and_pending_today_but_breaks_on_skip(self):
        self.med("--start", day(-6), "--interval", 2)
        for offset in (-4, -2):
            self.invoke("dose", "Pip", "Chew", "--date", day(offset))
        self.assertEqual(self.report("adherence")["overall"]["streak"], 2)
        self.invoke("dose", "Pip", "Chew", "--status", "skipped", "--reason", "unavailable")
        self.assertEqual(self.report("adherence")["overall"]["streak"], 0)
        self.invoke("dose", "Pip", "Chew", "--status", "late")
        self.assertEqual(self.report("adherence")["overall"]["streak"], 3)
        self.assertEqual(self.report("adherence", "--days", 2)["overall"]["streak"], 1)

    def test_overall_streak_requires_all_meds_filters_and_rates_weight_slots(self):
        self.med("--start", day(-1), "--times", "10:00,14:00")
        self.med("--start", day(-1), "--times", "09:00", name="Drops")
        for slot in (1, 2):
            for offset in (-1, 0):
                self.invoke("dose", "Pip", "Chew", "--date", day(offset), "--slot", slot, "--time", "09:59")
        self.invoke("dose", "Pip", "Drops", "--time", "10:00")
        stats = self.report("adherence")
        self.assertEqual([row["streak"] for row in stats["medications"]], [2, 1])
        self.assertEqual(stats["overall"]["streak"], 1)
        self.assertEqual(stats["overall"]["on_time_pct"], 80)
        filtered = self.report("adherence", "--pet", "pip", "--med", "CHEW", "--from", day(-1))
        self.assertEqual(filtered["overall"]["scheduled"], 4)

    def test_weekdays_and_monthly_use_same_calendar_for_agenda_and_adherence(self):
        start = date(2024, 2, 28)
        end = date(2024, 3, 1)
        self.med("--day", 31, today=start)
        self.med("--weekdays", "wed,fri", name="Drops", today=start)
        agenda = self.report("agenda", "--days", 2, today=start)["doses"]
        self.assertEqual([row["date"] for row in agenda], [str(start), "2024-02-29", str(end)])
        self.invoke("dose", "Pip", "Chew", "--date", "2024-02-29", today=end)
        stats = self.report("adherence", "--days", 3, today=end)["overall"]
        self.assertEqual([stats[key] for key in ("scheduled", "given", "missed", "pending")], [3, 1, 1, 1])

    def test_history_filters_inclusive_newest_id_first_and_show_limit(self):
        self.med("--start", day(-2))
        for offset in (-1, -2, 0):
            self.invoke("dose", "Pip", "Chew", "--date", day(offset), "--note", "line\none")
        self.invoke("task", "Pip", "Bath", "--interval", 30)
        self.invoke("done", "Pip", "Bath")
        history = self.report("history", "--pet", "Pip", "--from", day(-1), "--to", TODAY)["history"]
        self.assertEqual([row["status"] for row in history], ["done", "given", "given"])
        self.assertEqual(len(self.report("history", "--status", "done")["history"]), 1)
        self.assertEqual(len(self.report("history", "--med", "chew", "--limit", 2)["history"]), 2)
        self.assertEqual(len(self.report("show", "Pip", "--limit", 1)["recent_doses"]), 1)
        self.assertIn("line one", self.invoke("history"))

    def test_bad_report_windows_and_filters(self):
        self.unchanged("history", "--from", TODAY, "--to", day(-1))
        self.unchanged("history", "--status", "pending", status=2)
        self.unchanged("adherence", "--to", day(1))
        self.unchanged("adherence", "--days", 0, status=2)
        self.unchanged("adherence", "--from", TODAY, "--days", 1, status=2)
        self.unchanged("agenda", "--days", -1, status=2)
        self.unchanged("agenda", "--days", 3661)

    def test_list_next_pending_slot_earliest_task_and_scheduled_visit(self):
        self.med("--times", "08:00,10:00")
        self.med("--times", "09:00", name="Drops")
        self.invoke("dose", "Pip", "Chew", "--slot", 1, "--status", "skipped", "--reason", "away")
        self.invoke("task", "Pip", "Bath", "--interval", 7)
        self.invoke("task", "Pip", "Nails", "--interval", 10, "--start", day(-1))
        self.invoke("visit", "Pip", day(4), "--reason", "Check")
        self.invoke("visit", "Pip", day(1), "--reason", "Earlier", "--status", "cancelled")
        row = self.report("list")["pets"][0]
        self.assertEqual(row["next_dose"]["medication"], "Drops")
        self.assertEqual(row["next_task"]["name"], "Nails")
        self.assertEqual(row["next_visit"]["days_left"], 4)

    def test_stats_calendar_week_month_active_courses_and_refills(self):
        self.med("--start", day(-7), "--supply", 1, "--threshold", "0.3")
        self.med("--start", day(1), name="Future")
        self.med("--start", day(-1), "--end", day(-1), name="Ended")
        for offset in (-6, -5, -1, 0):
            self.invoke("dose", "Pip", "Chew", "--date", day(offset))
        self.invoke("task", "Pip", "Nails", "--interval", 14, "--start", day(-1))
        self.invoke("visit", "Pip", day(14), "--reason", "Check")
        self.assertEqual(self.report("stats"), {"as_of": str(TODAY), "pets": 1, "active_meds": 1,
                                               "doses_this_week": 3, "doses_this_month": 2, "overdue_tasks": 1,
                                               "low_supply_meds": 1, "upcoming_visits": 1})


class CareTests(PawLedgerCase):
    def setUp(self):
        super().setUp()
        self.invoke("add", "Pip")

    def task(self):
        return self.report("show", "Pip")["tasks"][0]

    def test_interval_overdue_and_last_done_from_most_recent_completion(self):
        self.invoke("task", "Pip", "Nails", "--interval", 14, "--start", day(-30))
        self.assertIsNone(self.task()["last_done"])
        self.assertIn("OVERDUE 30d", self.invoke("agenda"))
        self.invoke("done", "PIP", "NAILS", "--date", day(-4), "--who", "Pat", "--note", "all four")
        self.invoke("done", "Pip", "Nails", "--date", day(-28))
        self.assertEqual(self.task()["last_done"], str(day(-4)))
        self.assertEqual(self.task()["due"], str(day(10)))
        self.assertFalse(self.report("agenda", "--days", 9)["tasks"])
        self.assertEqual(len(self.report("agenda", "--days", 10)["tasks"]), 1)
        self.assertIn("all four", self.invoke("history", "--status", "done"))

    def test_weekdays_first_matching_day_and_next_strictly_after_completion(self):
        self.invoke("task", "Pip", "Groom", "--weekdays", "mon,fri", "--start", day(-4))
        self.assertEqual(self.task()["due"], str(day(-1)))
        self.invoke("done", "Pip", "Groom", "--date", day(-1))
        self.assertEqual(self.task()["due"], str(day(2)))
        self.invoke("done", "Pip", "Groom", today=day(2))
        self.assertEqual(self.report("show", "Pip", today=day(2))["tasks"][0]["due"], str(day(6)))

    def test_snooze_overdue_then_future_completion_clears_it(self):
        self.invoke("task", "Pip", "Litter", "--interval", 1, "--start", day(-5))
        self.invoke("snooze", "Pip", "Litter", "--days", 2)
        self.assertEqual(self.task()["due"], str(day(2)))
        self.invoke("snooze", "Pip", "Litter", "--days", 3)
        self.assertEqual(self.task()["due"], str(day(5)))
        self.assertFalse(self.task()["overdue"])
        self.invoke("done", "Pip", "Litter")
        self.assertIsNone(self.task()["snooze_until"])
        self.assertEqual(self.task()["due"], str(day(1)))

    def test_backfill_before_latest_does_not_clear_current_snooze(self):
        self.invoke("task", "Pip", "Feeding", "--interval", 1, "--start", day(-5))
        self.invoke("done", "Pip", "Feeding", "--date", day(-2))
        self.invoke("snooze", "Pip", "Feeding", "--days", 1)
        self.invoke("done", "Pip", "Feeding", "--date", day(-4))
        self.assertEqual(self.task()["snooze_until"], str(day(1)))
        self.assertEqual(self.report("agenda", today=day(2))["tasks"][0]["days_left"], -1)

    def test_task_rejects_invalid_rules_names_and_completion_dates(self):
        for args in ([], ["--interval", 0], ["--weekdays", "sun,mon", "--interval", 1], ["--weekdays", "bad"]):
            self.unchanged("task", "Pip", "Bath", *args, status=2)
        self.invoke("task", "Pip", "Bath", "--interval", 10)
        self.unchanged("task", "Pip", "BATH", "--interval", 1)
        self.unchanged("snooze", "Pip", "Bath", "--days", 0, status=2)
        for offset in (-1, 1):
            self.unchanged("done", "Pip", "Bath", "--date", day(offset))

    def test_calendar_overflow_has_no_partial_task_log(self):
        self.invoke("task", "Pip", "Groom", "--interval", 3, today=date.max)
        self.unchanged("done", "Pip", "Groom", today=date.max)
        self.unchanged("snooze", "Pip", "Groom", "--days", 2, today=date.max)

    def test_past_visit_cost_notes_overdue_follow_up_and_clearing(self):
        visit = self.report("visit", "Pip", day(-10), "--reason", "Dental", "--notes", "check back",
                            "--follow-up", day(-2), "--time", "11:00", "--clinic", "Elm", "--cost", "45.90")["visit"]
        self.assertEqual((visit["status"], visit["cost_cents"]), ("done", 4590))
        self.assertEqual(self.report("agenda")["follow_ups"][0]["days_left"], -2)
        self.assertIn("OVERDUE 2d", self.invoke("agenda"))
        self.assertIn("check back", self.invoke("show", "Pip"))
        self.invoke("visit-status", visit["id"], "done", "--follow-up", "")
        self.assertEqual(self.report("agenda")["follow_ups"], [])

    def test_upcoming_visit_boundary_cancellation_and_done(self):
        visit = self.report("visit", "Pip", day(3), "--reason", "Exam", "--follow-up", day(5))["visit"]
        self.assertFalse(self.report("agenda", "--days", 2)["visits"])
        self.assertEqual(self.report("agenda", "--days", 3)["visits"][0]["days_left"], 3)
        self.unchanged("visit-status", visit["id"], "done")
        self.invoke("visit-status", visit["id"], "cancelled")
        self.assertFalse(self.report("agenda", "--days", 5)["follow_ups"])
        self.assertEqual(self.report("stats")["upcoming_visits"], 0)
        self.invoke("visit-status", visit["id"], "done", today=day(3))
        agenda = self.report("agenda", "--days", 2, today=day(3))
        self.assertFalse(agenda["visits"])
        self.assertEqual(agenda["follow_ups"][0]["follow_up"], str(day(5)))

    def test_visit_validation(self):
        for flag, value, code in (("--cost", "0.005", 2), ("--cost", -3, 2), ("--status", "missed", 2),
                                  ("--follow-up", day(-1), 1), ("--time", "24:00", 2)):
            self.unchanged("visit", "Pip", TODAY, "--reason", "Review", flag, value, status=code)
        self.unchanged("visit", "Pip", TODAY, "--reason", " ")

    def test_weight_trend_uses_latest_at_each_cutoff_even_when_backfilled(self):
        for offset, kg in ((0, "5.3"), (-30, "5.55"), (-89, "5.9"), (-91, "5"), (-100, "4.9"), (-31, "5.2")):
            self.invoke("weight", "Pip", kg, "--date", day(offset))
        result = self.report("weights", "Pip")
        self.assertEqual(result["weights"][0]["kg"], "4.9")
        self.assertEqual(result["trend"], {"latest_kg": "5.3", "change_kg": "0.4", "change_30d_kg": "-0.25",
                                           "change_90d_kg": "0.3", "min_kg": "4.9", "max_kg": "5.9"})
        self.assertEqual(result["trend"], self.report("show", "Pip")["trend"])

    def test_weights_no_entries_and_same_day_measurements(self):
        self.assertIsNone(self.report("weights", "Pip")["trend"])
        self.invoke("weight", "Pip", "1.01")
        self.invoke("weight", "Pip", "1.005", "--note", "after walk")
        self.assertEqual(self.report("weights", "Pip")["trend"]["change_90d_kg"], "-0.005")
        self.assertIn("after walk", self.invoke("weights", "Pip"))

    def test_weight_storage_is_decimal_kg_with_one_gram_resolution(self):
        self.invoke("weight", "Pip", "3.101")
        self.invoke("weight", "Pip", "3.100")
        self.assertEqual([row["kg"] for row in self.data()["weights"]], ["3.101", "3.1"])
        self.assertEqual(self.report("weights", "Pip")["trend"]["change_kg"], "-0.001")

    def test_weights_reject_non_positive_bad_precision_and_future(self):
        for amount, code in ((0, 1), ("-1", 2), ("0.0001", 2), ("NaN", 2)):
            self.unchanged("weight", "Pip", amount, status=code)
        self.unchanged("weight", "Pip", 10, "--date", day(1))


class StorageTests(PawLedgerCase):
    def invalid(self, data):
        self.db.write_text(json.dumps(data), encoding="utf-8")
        error = self.unchanged("sample", "--force")
        self.assertIn("invalid database", error)
        return error

    def test_replacement_is_flushed_and_beside_target(self):
        real_replace = os.replace
        with patch("pawledger.storage.os.fsync", wraps=os.fsync) as sync:
            def check(source, target):
                sync.assert_called_once()
                self.assertEqual(Path(source).parent, self.base)
                self.assertEqual(Path(target), self.db)
                self.assertEqual(load_database(Path(source), TODAY).pet("Pip").id, 1)
                real_replace(source, target)

            with patch("pawledger.storage.os.replace", side_effect=check) as swap:
                self.invoke("add", "Pip")
                swap.assert_called_once()
        self.assertEqual(list(self.base.iterdir()), [self.db])

    def test_failed_replace_preserves_snapshot_and_removes_temp(self):
        self.invoke("sample")
        with patch("pawledger.storage.os.replace", side_effect=OSError("cannot replace")):
            self.assertIn("cannot replace", self.unchanged("dose", "Maple", "Joint chew"))
        self.assertEqual(list(self.base.iterdir()), [self.db])

    def test_failed_fsync_leaves_no_new_file(self):
        with patch("pawledger.storage.os.fsync", side_effect=OSError("disk full")):
            self.unchanged("add", "Pip")
        self.assertFalse(list(self.base.iterdir()))

    def test_missing_parent_and_symlink_database_rejected(self):
        self.unchanged("add", "Pip", db=self.base / "missing" / "db.json")
        self.invoke("sample")
        self.copy.symlink_to(self.db)
        self.assertIn("symlink", self.unchanged("sample", "--force", db=self.copy))
        self.assertTrue(self.copy.is_symlink())

    def test_direct_write_validates_proposed_and_existing_snapshots(self):
        self.invoke("sample")
        before = self.db.read_bytes()
        invalid = Database(next_id=2, pets={2: Pet(1, "Pip")})
        with self.assertRaises(ValueError):
            write_database(self.db, invalid, TODAY)
        self.assertEqual(self.db.read_bytes(), before)
        self.db.write_bytes(b"{")
        with self.assertRaisesRegex(ValueError, "invalid database"):
            write_database(self.db, Database(), TODAY)
        self.assertEqual(self.db.read_bytes(), b"{")

    def test_invalid_bytes_duplicate_keys_and_truncated_json_never_replaced(self):
        for raw in (b"\xff", b"", b"{", b"[]", b'{"version":1,"version":2}', b'{"nested":{"a":1,"a":1}}'):
            with self.subTest(raw=raw):
                self.db.write_bytes(raw)
                self.assertIn("invalid database", self.unchanged("sample", "--force"))
                self.unchanged("add", "Pip")

    def test_version_envelope_counter_and_array_types(self):
        data = sample_database(TODAY).snapshot()
        for changes in ({"version": True}, {"version": 2}, {"version": "1"}, {"next_id": 1}, {"next_id": False},
                        {"next_id": 5.5}, {"extra": 0}, {"doses": {}}, {"visits": [None]}):
            with self.subTest(changes=changes):
                self.invalid({**data, **changes})
        del data["weights"]
        self.invalid(data)

    def test_full_record_fields_types_and_strict_dates(self):
        for section, changes in (("pets", {"id": True}), ("pets", {"archived": 0}), ("pets", {"breed": []}),
                                 ("medications", {"supply_milli": 0.5}), ("medications", {"times": "08:70"}),
                                 ("medications", {"pauses": ""}), ("medications", {"day": True}),
                                 ("doses", {"date": "20270101"}), ("doses", {"who": {}}), ("tasks", {"oops": 0}),
                                 ("completions", {"date": None}), ("visits", {"cost_cents": -1}),
                                 ("weights", {"kg": False}), ("weights", {"kg": "0"}), ("weights", {"kg": 1.1})):
            with self.subTest(section=section, changes=changes):
                data = sample_database(TODAY).snapshot()
                data[section][0].update(changes)
                self.invalid(data)
        data = sample_database(TODAY).snapshot()
        del data["pets"][0]["phone"]
        self.invalid(data)

    def test_duplicate_names_and_global_or_local_ids(self):
        data = sample_database(TODAY).snapshot()
        data["pets"][1]["name"] = "MAPLE"
        self.assertIn("duplicate pet", self.invalid(data))
        data = sample_database(TODAY).snapshot()
        data["weights"][0]["id"] = 1
        self.assertIn("duplicate id", self.invalid(data))
        data = sample_database(TODAY).snapshot()
        data["visits"].append(data["visits"][0])
        self.assertIn("duplicate visit", self.invalid(data))

    def test_orphans_cross_pet_links_and_bad_completion_dates(self):
        for section in SECTIONS.values():
            if section != "pets":
                data = sample_database(TODAY).snapshot()
                data[section][0]["pet_id"] = 99
                self.assertIn("unknown pet", self.invalid(data))
        for section in ("doses", "completions"):
            data = sample_database(TODAY).snapshot()
            data[section][0]["pet_id"] = 2
            self.invalid(data)
        data = sample_database(TODAY).snapshot()
        data["completions"][0]["date"] = str(day(-200))
        self.invalid(data)

    def test_reject_impossible_doses_and_unacknowledged_duplicates(self):
        for changes in ({"date": str(day(-2))}, {"slot": 2}, {"debited_milli": 501}, {"status": "done"},
                        {"time": "09:00"}, {"status": "skipped", "reason": "oops"}, {"forced": 0}):
            with self.subTest(changes=changes):
                data = sample_database(TODAY).snapshot()
                data["doses"][0].update(changes)
                self.invalid(data)
        data = sample_database(TODAY).snapshot()
        data["doses"].append({**data["doses"][0], "id": data["next_id"]})
        data["next_id"] += 1
        self.assertIn("conflicts", self.invalid(data))

    def test_no_future_logs_pause_birthdate_or_completed_visit(self):
        for section, changes in (("pets", {"birthdate": str(day(1))}), ("medications", {"pauses": [str(day(1))]}),
                                 ("visits", {"status": "done"}), ("doses", {"date": str(day(1))}),
                                 ("completions", {"date": str(day(1))}), ("weights", {"date": str(day(1))})):
            data = sample_database(TODAY).snapshot()
            data[section][0].update(changes)
            self.assertIn("future", self.invalid(data))


class CsvTests(PawLedgerCase):
    def read_rows(self):
        with self.csv.open(encoding="utf-8", newline="") as handle:
            return list(csv.DictReader(handle))

    def write_rows(self, rows, header=CSV_FIELDS, encoding="utf-8"):
        with self.csv.open("w", encoding=encoding, newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=header)
            writer.writeheader()
            writer.writerows(rows)

    def round_trip(self, today=TODAY):
        self.invoke("export-csv", self.csv, today=today)
        self.invoke("import-csv", self.csv, db=self.copy, today=today)
        self.assertEqual(self.db.read_bytes(), self.copy.read_bytes())
        second = self.base / "copy.csv"
        self.invoke("export", second, db=self.copy, today=today)
        self.assertEqual(self.csv.read_bytes(), second.read_bytes())

    def test_all_records_and_states_round_trip_losslessly(self):
        self.invoke("sample")
        self.invoke("edit", "Fig", "--notes", '雪, "tab"\t\r\nsecond line', "--microchip", "0004")
        self.invoke("dose", "Maple", "Joint chew", "--status", "skipped", "--reason", "later")
        self.invoke("dose", "Maple", "Joint chew", "--time", "08:10", "--who", "Jo")
        self.invoke("dose", "Maple", "Joint chew", "--force", "--note", "confirmed")
        self.invoke("disable", "Maple", "Joint chew")
        self.invoke("snooze", "Fig", "Litter", "--days", 3)
        self.invoke("visit", "Maple", TODAY, "--reason", "Check", "--cost", 0, "--follow-up", day(30))
        self.invoke("archive", "Fig")
        self.invoke("enable", "Maple", "Joint chew", today=day(2))
        self.invoke("disable", "Maple", "Joint chew", today=day(4))
        self.round_trip(day(4))
        self.assertEqual({row["type"] for row in self.read_rows()}, {*SECTIONS, "next_id"})

    def test_transfer_messages_use_singular_only_for_one_pet(self):
        self.assertEqual(self.invoke("export", self.csv), "exported 0 pets\n")
        self.invoke("add", "Pip")
        self.assertEqual(self.invoke("export", self.csv, "--force"), "exported 1 pet\n")
        self.assertEqual(self.invoke("import", self.csv, db=self.copy), "imported 1 pet\n")
        self.invoke("add", "Pat")
        self.assertEqual(self.invoke("export", self.csv, "--force"), "exported 2 pets\n")

    def test_round_trip_deleted_all_preserves_id_gaps(self):
        self.invoke("add", "Pip", "--weight", "1.07")
        self.invoke("remove", "Pip", "--yes")
        self.round_trip()
        self.assertEqual(self.report("add", "Pat", db=self.copy)["pet"]["id"], 3)

    def test_large_notes_restore_csv_limit(self):
        limit = csv.field_size_limit()
        self.invoke("add", "Pip", "--notes", "🍃" * 150000)
        self.round_trip()
        self.assertEqual(csv.field_size_limit(), limit)

    def test_append_reordered_header_bom_noncontiguous_ids_keep_larger_counter(self):
        self.invoke("add", "Pip")
        self.invoke("export", self.csv)
        pet, counter = self.read_rows()
        self.write_rows([{**counter, "id": "21"}, {**pet, "id": "10", "name": "Pat"}],
                        header=tuple(reversed(CSV_FIELDS)), encoding="utf-8-sig")
        result = self.report("import", self.csv)
        self.assertEqual(result["imported"], 1)
        self.write_rows([{**pet, "id": "5", "name": "Tess"}, {**counter, "id": "6"}])
        self.invoke("import", self.csv)
        self.assertEqual(self.data()["next_id"], 21)
        self.assertEqual([row["id"] for row in self.data()["pets"]], [1, 5, 10])

    def test_duplicate_ids_or_names_in_batch_or_destination_abort(self):
        self.invoke("add", "Pip")
        self.invoke("export", self.csv)
        pet, counter = self.read_rows()
        for second in ({"id": "1", "name": "New"}, {"id": "3", "name": "PIP"},
                       {"id": "3", "name": "TESS"}, {"id": "2", "name": "New"}):
            self.write_rows([{**pet, "id": "2", "name": "Tess"}, {**pet, **second}, {**counter, "id": "4"}])
            self.unchanged("import", self.csv)

    def test_incoming_batch_cannot_attach_orphan_to_existing_pet(self):
        self.invoke("sample")
        self.invoke("export", self.csv)
        rows = self.read_rows()
        weight = next(row for row in rows if row["type"] == "weight")
        self.write_rows([{**weight, "id": "45"}, {"type": "next_id", "id": "46"}])
        self.assertIn("unknown pet", self.unchanged("import", self.csv))

    def test_bad_late_rows_reject_whole_batch_no_partial_writes(self):
        self.invoke("sample")
        self.invoke("export", self.csv)
        rows = self.read_rows()
        self.invoke("add", "Other", db=self.copy)
        self.invoke("remove", "Other", "--yes", db=self.copy)
        for changes in ({"kg": "1.0001"}, {"kg": "-100"}, {"date": str(day(1))}, {"date": "2027-02-29"},
                        {"kg": ""}, {"who": "unexpected"}, {"type": "other"}, {"pet_id": "99"}):
            with self.subTest(changes=changes):
                self.write_rows([*rows[:-2], {**rows[-2], **changes}, rows[-1]])
                self.assertIn("CSV line", self.unchanged("import", self.csv, db=self.copy))

    def test_bad_boolean_pause_schedule_and_log_debit(self):
        self.invoke("sample")
        self.invoke("export", self.csv)
        rows = self.read_rows()
        for kind, changes in (("pet", {"archived": "TRUE"}), ("medication", {"pauses": "bad"}),
                              ("medication", {"slots": "2"}), ("dose", {"debited_milli": "1001"}),
                              ("task", {"weekdays": "tue"}), ("completion", {"task_id": "99"}),
                              ("visit", {"status": "unknown"})):
            with self.subTest(kind=kind, changes=changes):
                self.write_rows([{**row, **changes} if row["type"] == kind else row for row in rows])
                self.unchanged("import", self.csv, db=self.copy)

    def test_snooze_must_extend_due_date_derived_from_completion(self):
        self.invoke("sample")
        self.invoke("export", self.csv)
        rows = self.read_rows()
        task = next(row for row in rows if row["type"] == "task" and row["name"] == "Nails")
        task["snooze_until"] = str(day(-3))
        self.write_rows(rows)
        self.assertIn("snooze", self.unchanged("import", self.csv, db=self.copy))
        task["snooze_until"] = str(day(-1))
        self.write_rows(rows)
        self.invoke("import", self.csv, db=self.copy)
        self.assertEqual(self.report("agenda", db=self.copy)["tasks"][0]["days_left"], -1)

    def test_counter_required_unique_and_above_all_ids(self):
        self.invoke("add", "Pip")
        self.invoke("export", self.csv)
        pet, counter = self.read_rows()
        for rows in ([pet], [pet, counter, counter], [pet, {**counter, "id": "1"}], [{**counter, "id": ""}]):
            self.write_rows(rows)
            self.unchanged("import", self.csv, db=self.copy)

    def test_csv_header_width_quoting_and_encoding_errors(self):
        self.invoke("add", "Pip")
        header = (",".join(CSV_FIELDS) + "\n").encode()
        for raw in (b"", b"type,id\n", header.replace(b",id,", b",name,"), header + b"pet,1\n",
                    header + b'"unterminated', header + b"\xff", header + b"," * len(CSV_FIELDS)):
            self.csv.write_bytes(raw)
            self.unchanged("import", self.csv)

    def test_export_never_clobbers_db_hard_link_or_symlink(self):
        self.invoke("sample")
        self.unchanged("export", self.db, "--force")
        self.csv.hardlink_to(self.db)
        self.unchanged("export", self.csv, "--force")
        self.copy.symlink_to(self.csv)
        self.unchanged("export", self.copy, "--force")
        self.assertTrue(self.copy.is_symlink())

    def test_export_overwrite_guard_and_failed_atomic_replace(self):
        self.invoke("sample")
        self.csv.write_bytes(b"original")
        self.assertIn("--force", self.unchanged("export", self.csv))
        with patch("pawledger.storage.os.replace", side_effect=OSError("error")):
            self.unchanged("export", self.csv, "--force")
        self.assertEqual(self.csv.read_bytes(), b"original")
        self.assertEqual(set(self.base.iterdir()), {self.db, self.csv})
        self.invoke("export", self.csv, "--force")
        self.assertTrue(self.read_rows())


if __name__ == "__main__":
    unittest.main()
