import json
from io import StringIO
from pathlib import Path
import tempfile
import unittest

from loglens.cli import main
from loglens.parser import LogRecord, parse_line, parse_lines
from loglens.stats import calculate_stats, filter_records, normalize_message, percentile


class ParserTests(unittest.TestCase):
    def test_text_log_and_level_alias(self):
        record = parse_line("2026-12-26T10:15:00Z WARN disk nearly full", "text")
        self.assertEqual(record.level, "WARNING")
        self.assertEqual(record.message, "disk nearly full")
        self.assertEqual(record.timestamp.hour, 10)

    def test_access_log_status_and_request_time(self):
        record = parse_line(
            '127.0.0.1 - - [26/Dec/2026:10:16:00 +0000] '
            '"GET /missing HTTP/1.1" 404 12 "-" "curl" rt=0.125',
            "access",
        )
        self.assertEqual(record.status_code, 404)
        self.assertEqual(record.level, "WARNING")
        self.assertEqual(record.response_time_ms, 125)
        self.assertIn("/missing", record.message)

    def test_json_line_fields_and_seconds_conversion(self):
        record = parse_line(
            '{"@timestamp":"2026-12-26T10:17:00Z","severity":"err",'
            '"msg":"bad","statusCode":503,"request_time":0.25}',
            "json",
        )
        self.assertEqual(record.level, "ERROR")
        self.assertEqual(record.status_code, 503)
        self.assertEqual(record.response_time_ms, 250)
        with_unit = parse_line(
            '{"timestamp":"2026-12-26T10:17:00Z","message":"slow", "request_time":"0.25s"}',
            "json",
        )
        self.assertEqual(with_unit.response_time_ms, 250)

    def test_malformed_and_empty_lines_are_counted(self):
        result = parse_lines(["bad line\n", "\n", '{"message":"ok"}\n'])
        self.assertEqual(result.total_lines, 3)
        self.assertEqual(result.parsed_lines, 1)
        self.assertEqual(result.malformed_lines, 1)
        self.assertEqual(result.empty_lines, 1)


class StatsTests(unittest.TestCase):
    def test_normalization_strips_ids_and_numbers(self):
        self.assertEqual(
            normalize_message("failed id=abc123 for user 42 took 12ms"),
            "failed id=<id> for user <n> took <n>ms",
        )

    def test_percentiles_use_linear_interpolation(self):
        values = [100, 200, 300, 400]
        self.assertEqual(percentile(values, 50), 250)
        self.assertEqual(percentile(values, 90), 370)
        self.assertEqual(percentile(values, 99), 397)
        self.assertIsNone(percentile([], 50))

    def test_stats_counts_statuses_error_rate_and_top_errors(self):
        result = parse_lines(
            [
                "2026-12-26T10:00:00Z INFO ready\n",
                "2026-12-26T10:01:00Z ERROR failed id=abc123\n",
                "2026-12-26T10:02:00Z ERROR failed id=def456\n",
                "2026-12-26T10:03:00Z INFO slow\n",
            ]
        )
        records = [
            result.records[0],
            LogRecord(result.records[1].timestamp, result.records[1].level, result.records[1].message, 500, 100),
            LogRecord(result.records[2].timestamp, result.records[2].level, result.records[2].message, 404, 200),
            LogRecord(result.records[3].timestamp, result.records[3].level, result.records[3].message, 200, 300),
        ]
        stats = calculate_stats(records, result, top_n=1)
        self.assertEqual(stats.by_level, {"ERROR": 2, "INFO": 2})
        self.assertEqual(stats.status_codes, {200: 1, 404: 1, 500: 1})
        self.assertEqual(stats.top_errors, [{"message": "failed id=<id>", "count": 2}])
        self.assertEqual(stats.error_rate, 0.5)

    def test_filters_are_inclusive_and_support_levels(self):
        records = parse_lines(
            [
                "2026-12-26T10:00:00Z INFO first\n",
                "2026-12-26T10:01:00Z ERROR second\n",
                "2026-12-26T10:02:00Z INFO third\n",
            ],
            "text",
        ).records
        selected = filter_records(
            records,
            since="2026-12-26T10:01:00Z",
            until="2026-12-26T10:02:00Z",
            levels="ERROR,INFO",
        )
        self.assertEqual([record.message for record in selected], ["second", "third"])


class CliTests(unittest.TestCase):
    def test_json_output(self):
        stdout = StringIO()
        code = main(
            ["--json", "--top", "1"],
            stdin=StringIO("2026-12-26T10:00:00Z INFO ok\n2026-12-26T10:01:00Z ERROR bad 7\n"),
            stdout=stdout,
        )
        self.assertEqual(code, 0)
        data = json.loads(stdout.getvalue())
        self.assertEqual(data["parsed_lines"], 2)
        self.assertEqual(data["error_rate"], 0.5)
        self.assertEqual(data["top_errors"][0]["message"], "bad <n>")

    def test_file_argument_and_fail_on_error_rate(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.log"
            path.write_text("2026-12-26T10:00:00Z ERROR bad\n", encoding="utf-8")
            stdout = StringIO()
            code = main(
                [str(path), "--fail-on-error-rate", "1"],
                stdout=stdout,
            )
        self.assertEqual(code, 1)
        self.assertIn("Error rate: 100.00%", stdout.getvalue())


if __name__ == "__main__":
    unittest.main()
