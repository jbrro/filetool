"""Statistics calculations for parsed log records."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
import re
from typing import Iterable

from .parser import LogRecord, ParseResult, normalize_level


ERROR_LEVELS = frozenset({"ALERT", "CRITICAL", "EMERGENCY", "ERROR", "FATAL", "PANIC", "SEVERE"})
_UUID_RE = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}\b", re.I
)
_HEX_ID_RE = re.compile(r"\b0x[0-9a-f]+\b|\b[0-9a-f]{16,}\b", re.I)
_KEYED_ID_RE = re.compile(
    r"\b(?:id|user_id|request_id|trace_id|order_id|session_id|uuid|account_id)\b"
    r"\s*(?P<separator>[:=])\s*[\"']?[A-Za-z0-9_.:/-]+[\"']?",
    re.I,
)
_NUMBER_RE = re.compile(r"(?<![A-Za-z0-9])\d+(?:\.\d+)?")


@dataclass
class LogStats:
    """Aggregated statistics for a collection of parsed records."""

    total_lines: int
    parsed_lines: int
    malformed_lines: int
    empty_lines: int
    by_level: dict[str, int]
    by_hour: dict[str, int]
    top_errors: list[dict[str, object]]
    status_codes: dict[int, int]
    response_time_percentiles: dict[str, float | None]
    error_count: int
    error_rate: float

    @property
    def status_code_distribution(self) -> dict[int, int]:
        """Alias with a descriptive name for callers that prefer it."""
        return self.status_codes

    def to_dict(self) -> dict[str, object]:
        """Return a JSON-serializable representation."""
        return {
            "total_lines": self.total_lines,
            "parsed_lines": self.parsed_lines,
            "malformed_lines": self.malformed_lines,
            "empty_lines": self.empty_lines,
            "by_level": dict(self.by_level),
            "by_hour": dict(self.by_hour),
            "top_errors": list(self.top_errors),
            "status_codes": {str(code): count for code, count in self.status_codes.items()},
            "response_time_percentiles": dict(self.response_time_percentiles),
            "error_count": self.error_count,
            "error_rate": self.error_rate,
        }


Stats = LogStats


def normalize_message(message: object) -> str:
    """Replace IDs and numeric values with stable placeholders."""
    text = str(message)
    text = _UUID_RE.sub("<id>", text)
    text = _HEX_ID_RE.sub("<id>", text)

    def replace_keyed(match: re.Match[str]) -> str:
        return match.group(0)[: match.group(0).find(match.group("separator")) + 1] + "<id>"

    text = _KEYED_ID_RE.sub(replace_keyed, text)
    text = _NUMBER_RE.sub("<n>", text)
    return " ".join(text.split())


def percentile(values: Iterable[float], percent: float) -> float | None:
    """Calculate a linearly interpolated percentile, returning ``None`` when empty."""
    if not 0 <= percent <= 100:
        raise ValueError("percentile must be between 0 and 100")
    ordered = sorted(float(value) for value in values)
    if not ordered:
        return None
    position = (len(ordered) - 1) * (percent / 100)
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    fraction = position - lower
    return ordered[lower] + (ordered[upper] - ordered[lower]) * fraction


def parse_filter_datetime(value: str | datetime | None) -> datetime | None:
    """Parse an ISO filter timestamp and normalize ``Z`` syntax."""
    if value is None or isinstance(value, datetime):
        return value
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(text)
    except ValueError as error:
        raise ValueError(f"invalid ISO timestamp: {value}") from error


def _comparable_datetime(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def filter_records(
    records: Iterable[LogRecord],
    since: str | datetime | None = None,
    until: str | datetime | None = None,
    levels: str | Iterable[str] | None = None,
) -> list[LogRecord]:
    """Filter records by inclusive timestamp bounds and normalized levels."""
    since_value = parse_filter_datetime(since)
    until_value = parse_filter_datetime(until)
    since_comparable = _comparable_datetime(since_value) if since_value else None
    until_comparable = _comparable_datetime(until_value) if until_value else None
    if isinstance(levels, str):
        level_values = {normalize_level(value) for value in levels.split(",") if value.strip()}
    elif levels is None:
        level_values = set()
    else:
        level_values = {normalize_level(value) for value in levels if str(value).strip()}

    filtered: list[LogRecord] = []
    for record in records:
        record_level = normalize_level(record.level) or "UNKNOWN"
        if level_values and record_level not in level_values:
            continue
        if since_comparable is not None or until_comparable is not None:
            if record.timestamp is None:
                continue
            timestamp = _comparable_datetime(record.timestamp)
            if since_comparable is not None and timestamp < since_comparable:
                continue
            if until_comparable is not None and timestamp > until_comparable:
                continue
        filtered.append(record)
    return filtered


def _hour_key(timestamp: datetime) -> str:
    if timestamp.tzinfo is not None:
        return timestamp.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:00:00Z")
    return timestamp.strftime("%Y-%m-%dT%H:00:00")


def is_error(record: LogRecord) -> bool:
    """Return whether a record represents an error-level event."""
    return (normalize_level(record.level) in ERROR_LEVELS) or (
        record.status_code is not None and record.status_code >= 400
    )


def calculate_stats(
    records: Iterable[LogRecord],
    parse_result: ParseResult | None = None,
    top_n: int = 5,
) -> LogStats:
    """Calculate all supported aggregates for parsed records."""
    record_list = list(records)
    if parse_result is None:
        total_lines = len(record_list)
        malformed_lines = 0
        empty_lines = 0
    else:
        total_lines = parse_result.total_lines
        malformed_lines = parse_result.malformed_lines
        empty_lines = parse_result.empty_lines

    levels: Counter[str] = Counter()
    hours: Counter[str] = Counter()
    status_codes: Counter[int] = Counter()
    errors: Counter[str] = Counter()
    response_times: list[float] = []
    error_count = 0
    for record in record_list:
        levels[normalize_level(record.level) or "UNKNOWN"] += 1
        if record.timestamp is not None:
            hours[_hour_key(record.timestamp)] += 1
        if record.status_code is not None:
            status_codes[record.status_code] += 1
        if record.response_time_ms is not None:
            response_times.append(float(record.response_time_ms))
        if is_error(record):
            error_count += 1
            errors[normalize_message(record.message) or "<empty>"] += 1

    count = len(record_list)
    top_errors = [
        {"message": message, "count": count_value}
        for message, count_value in sorted(errors.items(), key=lambda item: (-item[1], item[0]))[: max(0, top_n)]
    ]
    return LogStats(
        total_lines=total_lines,
        parsed_lines=count,
        malformed_lines=malformed_lines,
        empty_lines=empty_lines,
        by_level=dict(sorted(levels.items())),
        by_hour=dict(sorted(hours.items())),
        top_errors=top_errors,
        status_codes=dict(sorted(status_codes.items())),
        response_time_percentiles={
            "p50": percentile(response_times, 50),
            "p90": percentile(response_times, 90),
            "p99": percentile(response_times, 99),
        },
        error_count=error_count,
        error_rate=(error_count / count) if count else 0.0,
    )

