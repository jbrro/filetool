"""Render tabular results, including empty selections with known headers."""

import csv
import json
import re
import unicodedata


def json_text(value, indent=None):
    return json.dumps(value, ensure_ascii=False, default=str, allow_nan=False, indent=indent)


def display(value):
    if isinstance(value, list):
        return ", ".join(f"{display(item['value'])} ({item['count']})" for item in value) or "-"
    if value is None or value == "":
        return "-"
    if isinstance(value, bool):
        return str(value).lower()
    return re.sub(r"[\x00-\x1f\x7f-\x9f]", lambda match: repr(match[0])[1:-1], str(value))


def width(text):
    return sum(2 if unicodedata.east_asian_width(char) in ("F", "W") else 1
               for char in text if not unicodedata.combining(char))


def write_table(fields, rows, stream):
    lines = [[display(name) for name in fields]]
    lines.extend([display(row[name]) for name in fields] for row in rows)
    widths = [max(map(width, column)) for column in zip(*lines)]
    lines.insert(1, ["-" * size for size in widths])
    for line in lines:
        cells = [text + " " * (size - width(text)) for text, size in zip(line, widths)]
        print("  ".join(cells).rstrip(), file=stream)


def write_output(fields, rows, output_format, stream):
    if output_format == "json":
        print(json_text(rows, indent=2), file=stream)
    elif output_format == "csv":
        writer = csv.writer(stream)
        writer.writerow(fields)
        for row in rows:
            values = (row[name] for name in fields)
            writer.writerow(json_text(value) if isinstance(value, list) else value for value in values)
    else:
        write_table(fields, rows, stream)
