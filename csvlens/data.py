"""Read delimited files without discarding their original cell text."""

import csv
import math
import re
from dataclasses import dataclass
from datetime import date
from io import StringIO


NULLS = {"", "na", "n/a", "nan", "none", "null"}
BOOLEANS = {"true": True, "false": False, "yes": True, "no": False}
DELIMITERS = {"comma": ",", "semicolon": ";", "tab": "\t"}
INTEGER = re.compile(r"[+-]?[0-9]+")
NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")


def is_null(text):
    return text.strip().casefold() in NULLS


def convert(text, kind):
    """Convert a cell or filter literal according to its column type."""
    if is_null(text):
        return None
    value = text.strip()
    if kind == "str":
        return text
    if kind == "bool" and value.casefold() in BOOLEANS:
        return BOOLEANS[value.casefold()]
    if kind == "int" and INTEGER.fullmatch(value):
        return int(value)
    if kind == "float" and NUMBER.fullmatch(value):
        number = float(value)
        if math.isfinite(number):
            return number
    if kind == "date" and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        return date.fromisoformat(value)
    raise ValueError(f"expected {kind}, got {text!r}")


def infer_type(values):
    present = [text for text in values if not is_null(text)]
    if present:
        for kind in ("int", "float", "date", "bool"):
            try:
                for text in present:
                    convert(text, kind)
            except ValueError:
                continue
            return kind
    return "str"


@dataclass
class Dataset:
    types: dict[str, str]
    rows: list[dict[str, str]]

    def typed_row(self, row):
        return {name: convert(row[name], kind) for name, kind in self.types.items()}


def detect_delimiter(stream):
    """Prefer consistent row widths, fewer leftover quotes, then a wider header."""
    sample = stream.read(8192)
    stream.seek(0)

    def score(delimiter):
        reader = csv.reader(StringIO(sample, newline=""), delimiter=delimiter)
        rows = [row for row in reader if row]
        if not rows or len(rows[0]) < 2:
            return 0, 0, 0
        width = len(rows[0])
        consistency = sum(len(row) == width for row in rows) / len(rows)
        quotes = sum(cell.count('"') for row in rows for cell in row)
        return consistency, -quotes, width

    return max(DELIMITERS.values(), key=score)


def read_rows(reader):
    header = next((row for row in reader if row), None)
    if not header:
        raise ValueError("empty file: expected a header row")
    names = [name.strip() for name in header]
    if not all(names):
        raise ValueError("column names cannot be empty")
    if len(set(names)) != len(names):
        raise ValueError("duplicate column names")
    rows = []
    for row in reader:
        if not row:
            continue
        if len(row) != len(names):
            raise ValueError(f"line {reader.line_num}: expected {len(names)} fields, got {len(row)}")
        rows.append(dict(zip(names, row)))
    return names, rows


def read_csv(path, delimiter=None):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, delimiter=delimiter or detect_delimiter(stream), strict=True)
        try:
            names, rows = read_rows(reader)
        except csv.Error as error:
            raise ValueError(f"line {reader.line_num}: invalid CSV: {error}") from error
    types = {name: infer_type(row[name] for row in rows) for name in names}
    return Dataset(types, rows)
