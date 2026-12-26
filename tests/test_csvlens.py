import csv
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from io import StringIO
from pathlib import Path

from csvlens.cli import main
from csvlens.data import convert, infer_type, read_csv
from csvlens.filters import compile_filter
from csvlens.stats import summarize


SAMPLE = Path(__file__).resolve().parents[1] / "sample_people.csv"


class DataTests(unittest.TestCase):
    def test_inference_is_independent_of_row_order(self):
        cases = [
            (["-1", "+2", "0", "1"], "int"),
            ([".25", "3", "-2.4e3", "NA"], "float"),
            (["2024-02-29", "2026-12-26"], "date"),
            (["True", "yes", "NO", "false"], "bool"),
            (["2025-02-29"], "str"),
            (["1", "yes"], "str"),
            (["2.5", "2024-04-01"], "str"),
            (["2024-01-01", "false"], "str"),
            (["inf", "-1e500"], "str"),
            (["", "N/A"], "str"),
            ([], "str"),
        ]
        for values, expected in cases:
            with self.subTest(values=values):
                self.assertEqual(infer_type(values), expected)
                self.assertEqual(infer_type(reversed(values)), expected)

    def test_null_spellings_do_not_hide_zero_or_false(self):
        for value in ("", " ", "NA", "n/a", "NaN", " None ", "NULL"):
            self.assertIsNone(convert(value, "int"))
        self.assertEqual(convert("0", "int"), 0)
        self.assertIs(convert("false", "bool"), False)
        self.assertEqual(convert("  hello ", "str"), "  hello ")

    def test_numeric_summary_and_top_ties(self):
        stats = {item["column"]: item for item in summarize(read_csv(SAMPLE))}
        self.assertEqual(stats["score"], {
            "column": "score", "type": "float", "count": 5, "nulls": 1,
            "unique": 4, "min": 75.0, "max": 91.0, "mean": 85.0, "median": 88.5,
            "top": [{"value": 88.5, "count": 2}, {"value": 91.0, "count": 1},
                    {"value": 75.0, "count": 1}],
        })
        self.assertEqual(stats["city"]["top"][0], {"value": "Beijing", "count": 2})
        self.assertIsNone(stats["city"]["mean"])
        self.assertEqual(stats["joined"]["min"], date(2023, 6, 14))
        self.assertIsNone(stats["active"]["median"])


class FilterTests(unittest.TestCase):
    def setUp(self):
        self.data = read_csv(SAMPLE)

    def names(self, expression):
        predicate = compile_filter(expression, self.data.types)
        return [row["name"] for row in self.data.rows if predicate(row)]

    def test_typed_conjunction(self):
        self.assertEqual(self.names("age>30 and city==Beijing"), ["Lin", "Bo"])
        self.assertEqual(self.names("joined < 2024-01-01 AND active == yes"), ["Bo"])
        self.assertEqual(self.names("age>=30.5 and score<=85"), ["Yan"])
        self.assertEqual(self.names("age!=null and active==false"), ["Mei"])

    def test_contains_and_membership(self):
        self.assertEqual(self.names("city contains jing"), ["Lin", "Bo"])
        self.assertEqual(self.names('city in (Beijing, "Portland, OR")'), ["Lin", "Bo", "An"])
        self.assertEqual(self.names("age in [28, 30, null]"), ["Mei", "An", "Kai"])
        self.assertEqual(self.names("city IN Shenzhen,Shanghai"), ["Mei", "Kai", "Yan"])

    def test_quoted_column_and_escaped_substring(self):
        predicate = compile_filter(r'''"full name" contains "A and \"B\""''', {"full name": "str"})
        self.assertTrue(predicate({"full name": 'A and "B", C'}))
        self.assertFalse(predicate({"full name": ""}))

    def test_malformed_conditions_are_rejected_before_reading_rows(self):
        for expression in ("", "age=1", "age>30 and", "age>xyz", "active==maybe", "bad==abc",
                           'city=="partial', "age > null", "joined < 2025-02-29", "age contains 4",
                           "city in ()", "city in (a,b]", "city in [a,]", "age>1 or active==yes"):
            with self.subTest(expression=expression), self.assertRaises(ValueError):
                compile_filter(expression, self.data.types)

    def test_python_syntax_is_not_executed(self):
        for expression in ('name==__import__("os").getcwd()', 'name==x;print("oops")',
                           "age > (30+1)", "name==str.upper('a')", "name==[x for x in y]"):
            with self.subTest(expression=expression), self.assertRaises(ValueError):
                compile_filter(expression, self.data.types)


class CliTests(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(sandbox.cleanup)
        self.path = Path(sandbox.name) / "example file.csv"

    def write(self, text):
        self.path.write_text(text, encoding="utf-8", newline="")
        return self.path

    def cli(self, path, *arguments, status=0):
        output, errors = StringIO(), StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            try:
                result = main([str(path), *arguments])
            except SystemExit as error:
                result = error.code
        self.assertEqual(result, status, errors.getvalue())
        if status:
            self.assertEqual(output.getvalue(), "")
            self.assertIn("csvlens", errors.getvalue())
            self.assertNotIn("Traceback", errors.getvalue())
            return errors.getvalue()
        self.assertEqual(errors.getvalue(), "")
        return output.getvalue()

    def records(self, path, *arguments):
        return json.loads(self.cli(path, *arguments, "--format", "json"))

    def test_delimiters_bom_and_quoted_multiline_cells(self):
        for delimiter in (",", ";", "\t"):
            with self.subTest(delimiter=delimiter):
                path = self.write(f'\ufeffid{delimiter}text\r\n1{delimiter}"甲,乙;\t""丙""\n丁"\r\n')
                self.assertEqual(self.records(path), [{"id": 1, "text": '甲,乙;\t"丙"\n丁'}])

    def test_dialect_uses_header_not_punctuation_in_data(self):
        path = self.write('a,b\nx;"0";2,y\n')
        self.assertEqual(self.records(path), [{"a": 'x;"0";2', "b": "y"}])

    def test_dialect_with_multiple_possible_separators(self):
        path = self.write('id;code,name\n6,"甲,乙;丙\t丁"\n')
        self.assertEqual(self.records(path), [{"id;code": 6, "name": "甲,乙;丙\t丁"}])
        path = self.write('"one\ntwo,three";text\na;"x;""0"";2"\n')
        self.assertEqual(self.records(path), [{"one\ntwo,three": "a", "text": 'x;"0";2'}])

    def test_explicit_delimiter_breaks_an_exact_tie(self):
        path = self.write("id;last,first\n3;Xu,Lin\n")
        self.assertEqual(self.records(path), [{"id;last": "3;Xu", "first": "Lin"}])
        self.assertEqual(self.records(path, "--delimiter", "semicolon"),
                         [{"id": 3, "last,first": "Xu,Lin"}])

    def test_default_head_and_explicit_limit(self):
        path = self.write("id\n" + "".join(f"{number}\n" for number in range(12)))
        self.assertEqual(self.cli(path), self.cli(path, "head"))
        self.assertEqual(len(self.records(path)), 10)
        self.assertEqual(len(self.records(path, "head", "--limit", "11")), 11)
        self.assertEqual(self.records(path, "--limit", "0"), [])

    def test_types_and_options_before_subcommand(self):
        rows = json.loads(self.cli(SAMPLE, "--format", "json", "--limit", "2", "cols"))
        self.assertEqual(rows, [{"column": "name", "type": "str"}, {"column": "age", "type": "int"}])

    def test_stable_typed_sort_nulls_last_both_ways(self):
        path = self.write("key;name\n10;A\n;B\n2;C\n10;D\n")
        for spec, expected in [("key", "CADB"), ("key:asc", "CADB"), ("key:desc", "ADCB")]:
            rows = self.records(path, "head", "--sort", spec)
            self.assertEqual("".join(row["name"] for row in rows), expected)
            self.assertIsNone(rows[-1]["key"])

    def test_filter_then_sort_then_limit(self):
        rows = self.records(SAMPLE, "filter", "age>30 and city==Beijing", "--limit", "1",
                            "--sort", "joined")
        self.assertEqual(rows, [{"name": "Bo", "age": 42, "city": "Beijing", "score": 88.5,
                                 "joined": "2023-06-14", "active": True}])

    def test_summary_limit_applies_to_columns_not_input(self):
        stats = self.records(SAMPLE, "stats", "--sort", "mean:desc", "--limit", "1")
        self.assertEqual(len(stats), 1)
        self.assertEqual((stats[0]["column"], stats[0]["mean"]), ("score", 85.0))

    def test_empty_and_even_sized_columns(self):
        path = self.write("amount,missing\n1,\n\n2,null\n")
        numbers, missing = self.records(path, "stats")
        self.assertEqual(numbers["median"], 1.5)
        self.assertEqual(missing, {"column": "missing", "type": "str", "count": 0, "nulls": 2,
                                   "unique": 0, "min": None, "max": None, "mean": None,
                                   "median": None, "top": []})

    def test_even_median_does_not_overflow_for_finite_floats(self):
        path = self.write("large\n1e308\n1e308\n")
        stats = self.records(path, "stats")[0]
        self.assertEqual(stats["median"], 1e308)
        self.assertEqual(stats["mean"], 1e308)

    def test_header_only_and_empty_matches(self):
        path = self.write("a,b\n")
        self.assertEqual(self.records(path, "head"), [])
        self.assertEqual(self.records(path, "stats")[0]["count"], 0)
        self.assertEqual(self.cli(path, "filter", "a==b", "--format", "csv").splitlines(), ["a,b"])
        self.assertIn("unknown filter column", self.cli(path, "filter", "x>1", status=1))
        self.assertEqual(self.records(SAMPLE, "filter", "age>99"), [])

    def test_csv_preserves_raw_values_and_quoting(self):
        path = self.write('id,active,note\n0002,Yes,"a,b\nc"\n')
        text = self.cli(path, "filter", "active==true", "--format", "csv")
        self.assertEqual(list(csv.reader(StringIO(text))), [["id", "active", "note"],
                                                          ["0002", "Yes", "a,b\nc"]])
        stats = list(csv.DictReader(StringIO(self.cli(path, "stats", "--format", "csv"))))
        self.assertEqual(json.loads(stats[0]["top"]), [{"value": 2, "count": 1}])

    def test_table_escapes_controls_and_aligns_wide_characters(self):
        path = self.write('name,note\n北京,"x\ny"\nA,\x1btest\n')
        self.assertEqual(self.cli(path).splitlines(), ["name  note", "----  --------",
                                                       r"北京  x\ny", r"A     \x1btest"])

    def test_input_errors(self):
        self.cli(self.path, status=1)
        self.path.write_bytes(b"a,b\n1,\xff\n")
        self.assertIn("UTF-8", self.cli(self.path, status=1))
        for text, detail in [("\n", "header"), ("a,a\n", "duplicate"), ("a, \n", "empty"),
                             ("a;b\n1\n", "line 2"), ('a,b\n1,"broken\n', "invalid CSV"),
                             ('a,b\n"x\ny",2\n1,2,3\n', "line 4")]:
            with self.subTest(text=text):
                self.assertIn(detail, self.cli(self.write(text), status=1))

    def test_query_and_sort_errors(self):
        for args in [("--sort", "missing"), ("--sort", "age:down"), ("stats", "--sort", "top"),
                     ("filter", "age>"), ("filter", "city in (a,b]")]:
            with self.subTest(args=args):
                self.cli(SAMPLE, *args, status=1)

    def test_usage_errors(self):
        for args in [("--limit", "-1"), ("head", "--limit", "x"), ("--format", "xml"), ("filter",)]:
            with self.subTest(args=args):
                self.assertIn("usage:", self.cli(SAMPLE, *args, status=2))
