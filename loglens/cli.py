"""Command-line interface for loglens."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys
from typing import TextIO

from . import __version__
from .parser import ParseResult, parse_lines
from .report import render
from .stats import calculate_stats, filter_records, parse_filter_datetime


def _nonnegative(value: str) -> int:
    try:
        parsed = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("must be an integer") from error
    if parsed < 0:
        raise argparse.ArgumentTypeError("must be non-negative")
    return parsed


def build_parser() -> argparse.ArgumentParser:
    """Build the argument parser used by the command-line entry point."""
    parser = argparse.ArgumentParser(prog="loglens", description="Analyze common log files.")
    parser.add_argument("files", nargs="*", help="log files to analyze; use - or omit for stdin")
    parser.add_argument(
        "--format",
        choices=("auto", "text", "json", "access"),
        default="auto",
        help="input format (default: auto)",
    )
    parser.add_argument("--top", type=_nonnegative, default=5, help="number of top errors (default: 5)")
    parser.add_argument("--since", help="inclusive ISO timestamp lower bound")
    parser.add_argument("--until", help="inclusive ISO timestamp upper bound")
    parser.add_argument(
        "--level",
        action="append",
        default=[],
        help="include only this level; repeat or use comma-separated values",
    )
    parser.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    parser.add_argument(
        "--fail-on-error-rate",
        type=float,
        metavar="RATE",
        help="exit 1 when error rate is at least RATE (0 to 1)",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def _sources(names: list[str], stdin: TextIO):
    if not names:
        yield "<stdin>", stdin, False
        return
    for name in names:
        if name == "-":
            yield "<stdin>", stdin, False
        else:
            stream = Path(name).open("r", encoding="utf-8", errors="replace")
            yield name, stream, True


def _parse_arguments(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    if args.fail_on_error_rate is not None and not 0 <= args.fail_on_error_rate <= 1:
        parser.error("--fail-on-error-rate must be between 0 and 1")
    try:
        parse_filter_datetime(args.since)
        parse_filter_datetime(args.until)
    except ValueError as error:
        parser.error(str(error))


def main(argv=None, stdin: TextIO | None = None, stdout: TextIO | None = None, stderr: TextIO | None = None):
    """Run the command-line interface and return a process exit code."""
    parser = build_parser()
    args = parser.parse_args(argv)
    _parse_arguments(parser, args)
    stdin = sys.stdin if stdin is None else stdin
    stdout = sys.stdout if stdout is None else stdout
    stderr = sys.stderr if stderr is None else stderr

    records = []
    total_lines = malformed_lines = empty_lines = 0
    opened: list[TextIO] = []
    try:
        for name, stream, should_close in _sources(args.files, stdin):
            if should_close:
                opened.append(stream)
            parsed = parse_lines(stream, args.format)
            records.extend(parsed.records)
            total_lines += parsed.total_lines
            malformed_lines += parsed.malformed_lines
            empty_lines += parsed.empty_lines
    except (OSError, UnicodeError) as error:
        print(f"loglens: {error}", file=stderr)
        return 2
    finally:
        for stream in opened:
            stream.close()

    records = filter_records(records, since=args.since, until=args.until, levels=args.level)
    parse_result = ParseResult(records, total_lines, malformed_lines, empty_lines)
    stats = calculate_stats(records, parse_result=parse_result, top_n=args.top)
    print(render(stats, as_json=args.json), file=stdout)
    if args.fail_on_error_rate is not None and stats.error_rate >= args.fail_on_error_rate:
        return 1
    return 0

