"""Command-line interface for csvlens."""

import argparse
import sys
from pathlib import Path

from .data import DELIMITERS, convert, read_csv
from .filters import compile_filter
from .output import write_output
from .stats import summarize


def nonnegative(text):
    try:
        value = int(text)
    except ValueError as error:
        raise argparse.ArgumentTypeError("limit must be an integer") from error
    if value < 0:
        raise argparse.ArgumentTypeError("limit must be non-negative")
    return value


def build_parser():
    parser = argparse.ArgumentParser(prog="csvlens", description="Inspect a CSV or TSV file.")
    parser.add_argument("file", type=Path, help="UTF-8 file with a header row")
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("head", help="preview the first 10 rows (default)")
    commands.add_parser("cols", help="list columns and inferred types")
    commands.add_parser("stats", help="summarize each column")
    query = commands.add_parser("filter", help="select rows matching an expression",
                                description="Join conditions with and. Operators: "
                                            "== != < <= > >= contains in (a,b).")
    query.add_argument("expression", nargs="+", help='e.g. "age>30 and city==Beijing"')
    for command in (parser, *commands.choices.values()):
        command.add_argument("--delimiter", choices=DELIMITERS, default=argparse.SUPPRESS,
                             help="specify the input delimiter instead of auto-detecting it")
        command.add_argument("--format", choices=("table", "json", "csv"),
                             default=argparse.SUPPRESS, help="output format (default: table)")
        command.add_argument("--limit", type=nonnegative, metavar="N", default=argparse.SUPPRESS,
                             help="maximum result rows after sorting")
        command.add_argument("--sort", metavar="COLUMN[:asc|desc]", default=argparse.SUPPRESS,
                             help="sort by an output column, nulls last")
    parser.set_defaults(command="head", format="table", delimiter=None, limit=None, sort=None)
    return parser


def sort_rows(rows, fields, spec, types):
    name, direction = spec, "asc"
    if spec not in fields and ":" in spec:
        name, direction = spec.rsplit(":", 1)
    if name not in fields:
        raise ValueError(f"unknown sort column {name!r}")
    if direction not in ("asc", "desc"):
        raise ValueError("sort direction must be asc or desc")
    if types is None and name == "top":
        raise ValueError("cannot sort by a list of top values")
    descending = direction == "desc"

    def key(row):
        value = convert(row[name], types[name]) if types else row[name]
        group = "number" if isinstance(value, (int, float)) else type(value).__name__
        return (value is None) != descending, group, value

    return sorted(rows, key=key, reverse=descending)


def select(data, args):
    if args.command == "cols":
        rows = [{"column": name, "type": kind} for name, kind in data.types.items()]
    elif args.command == "stats":
        rows = summarize(data)
    else:
        rows = data.rows
        if args.command == "filter":
            predicate = compile_filter(" ".join(args.expression), data.types)
            rows = [row for row in rows if predicate(row)]

    source_rows = args.command in ("head", "filter")
    fields = list(data.types if source_rows else rows[0])
    if args.sort is not None:
        rows = sort_rows(rows, fields, args.sort, data.types if source_rows else None)
    limit = 10 if args.command == "head" and args.limit is None else args.limit
    if limit is not None:
        rows = rows[:limit]
    if source_rows and args.format == "json":
        rows = [data.typed_row(row) for row in rows]
    return fields, rows


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        data = read_csv(args.file, DELIMITERS.get(args.delimiter))
        fields, rows = select(data, args)
        write_output(fields, rows, args.format, sys.stdout)
        return 0
    except UnicodeDecodeError:
        message = "invalid UTF-8 input"
    except OSError as error:
        message = error.strerror or str(error)
    except (ValueError, OverflowError) as error:
        message = str(error)
    print(f"csvlens: {args.file}: {message}", file=sys.stderr)
    return 1
