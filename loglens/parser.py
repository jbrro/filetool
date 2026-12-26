"""Parsing helpers for common log formats."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import json
import re
from typing import Iterable


_ISO_TIMESTAMP = r"\d{4}-\d{2}-\d{2}(?:T|\s+)\d{2}:\d{2}:\d{2}(?:[.,]\d+)?(?:Z|[+-]\d{2}:?\d{2})?"
_TEXT_RE = re.compile(
    rf"^\s*(?P<timestamp>{_ISO_TIMESTAMP})\s+(?P<level>[A-Za-z][A-Za-z0-9_.-]*)\s+(?P<message>.+?)\s*$"
)
_ACCESS_RE = re.compile(
    r'^\s*(?P<remote>\S+)\s+\S+\s+\S+\s+'
    r'\[(?P<timestamp>[^\]]+)\]\s+"(?P<request>[^"]*)"\s+'
    r'(?P<status>\d{3})(?:\s+(?P<size>\S+))?(?P<rest>.*)$'
)
_RESPONSE_VALUE_RE = re.compile(
    r"(?P<name>request_time|response_time|upstream_response_time|rt|latency)"
    r"\s*=\s*(?P<value>[0-9]+(?:\.[0-9]+)?)(?P<unit>ms|s)?",
    re.IGNORECASE,
)
_TRAILING_NUMBER_RE = re.compile(r"(?:^|\s)(?P<value>[0-9]+(?:\.[0-9]+)?)(?P<unit>ms|s)?\s*$", re.I)

_LEVEL_ALIASES = {
    "WARN": "WARNING",
    "ERR": "ERROR",
    "CRIT": "CRITICAL",
    "FATAL": "CRITICAL",
    "DBG": "DEBUG",
}


@dataclass(frozen=True)
class LogRecord:
    """One successfully parsed log entry."""

    timestamp: datetime | None
    level: str | None
    message: str
    status_code: int | None = None
    response_time_ms: float | None = None
    source_format: str = "unknown"


@dataclass
class ParseResult:
    """Parsed records and line-quality counters."""

    records: list[LogRecord]
    total_lines: int
    malformed_lines: int
    empty_lines: int

    @property
    def parsed_lines(self) -> int:
        return len(self.records)


def normalize_level(value: object) -> str | None:
    """Normalize a level name while preserving unknown level names."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    upper = text.upper().replace("-", "_")
    return _LEVEL_ALIASES.get(upper, upper)


def _parse_timestamp(value: object, access: bool = False) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return datetime.fromtimestamp(float(value))
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value).strip()
    if not text:
        return None
    if access:
        for pattern in ("%d/%b/%Y:%H:%M:%S %z", "%d/%b/%Y:%H:%M:%S"):
            try:
                return datetime.strptime(text, pattern)
            except ValueError:
                continue
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(text.replace(",", "."))
    except ValueError:
        return None


def _number(value: object) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    match = re.fullmatch(r"\s*([0-9]+(?:\.[0-9]+)?)\s*(ms|s|us)?\s*", str(value), re.I)
    if not match:
        return None
    amount = float(match.group(1))
    unit = (match.group(2) or "ms").lower()
    if unit == "s":
        amount *= 1000
    elif unit == "us":
        amount /= 1000
    return amount


def _number_with_default_unit(value: object, multiplier: float) -> float | None:
    amount = _number(value)
    if amount is None:
        return None
    if isinstance(value, str) and re.search(r"(?:ms|s|us)\s*$", value, re.I):
        return amount
    return amount * multiplier


def _nested_value(data: dict, paths: tuple[tuple[str, ...], ...]) -> object:
    for path in paths:
        current: object = data
        for part in path:
            if not isinstance(current, dict) or part not in current:
                break
            current = current[part]
        else:
            return current
    return None


def _status(value: object) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    match = re.search(r"\b(\d{3})\b", str(value))
    if not match:
        return None
    return int(match.group(1))


def _level_for_status(status_code: int | None) -> str:
    if status_code is not None and status_code >= 500:
        return "ERROR"
    if status_code is not None and status_code >= 400:
        return "WARNING"
    return "INFO"


def _parse_text(line: str) -> LogRecord | None:
    match = _TEXT_RE.match(line)
    if not match:
        return None
    timestamp = _parse_timestamp(match.group("timestamp"))
    if timestamp is None:
        return None
    return LogRecord(
        timestamp=timestamp,
        level=normalize_level(match.group("level")),
        message=match.group("message"),
        source_format="text",
    )


def _parse_access(line: str) -> LogRecord | None:
    match = _ACCESS_RE.match(line)
    if not match:
        return None
    timestamp = _parse_timestamp(match.group("timestamp"), access=True)
    status_code = _status(match.group("status"))
    if timestamp is None or status_code is None:
        return None

    request = match.group("request").strip()
    message = f"{request} returned {status_code}" if request else f"HTTP status {status_code}"
    response_time_ms = None
    named = _RESPONSE_VALUE_RE.search(match.group("rest"))
    if named:
        default_unit = "s" if named.group("name").lower() in {"request_time", "rt", "upstream_response_time"} else "ms"
        response_time_ms = _number(named.group("value") + (named.group("unit") or default_unit))
    else:
        trailing = _TRAILING_NUMBER_RE.search(match.group("rest"))
        if trailing:
            response_time_ms = _number(trailing.group("value") + (trailing.group("unit") or "s"))
    return LogRecord(
        timestamp=timestamp,
        level=_level_for_status(status_code),
        message=message,
        status_code=status_code,
        response_time_ms=response_time_ms,
        source_format="access",
    )


def _parse_json(line: str) -> LogRecord | None:
    try:
        value = json.loads(line)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(value, dict):
        return None

    timestamp_value = _nested_value(
        value,
        (
            ("timestamp",),
            ("@timestamp",),
            ("time",),
            ("datetime",),
            ("date",),
            ("ts",),
            ("log", "timestamp"),
        ),
    )
    timestamp = _parse_timestamp(timestamp_value)
    level = normalize_level(
        _nested_value(value, (("level",), ("severity",), ("log.level",), ("log", "level")))
    )
    message_value = _nested_value(value, (("message",), ("msg",), ("event",), ("log", "message")))
    message = str(message_value) if message_value is not None else json.dumps(value, sort_keys=True)
    status_code = _status(
        _nested_value(
            value,
            (("status",), ("status_code",), ("statusCode",), ("http.status_code",), ("http", "status")),
        )
    )
    response_time_ms = None
    for paths, multiplier in (
        ((("response_time_ms",), ("duration_ms",), ("latency_ms",), ("responseTimeMs",)), 1),
        ((("response_time",), ("duration",), ("latency",)), 1),
        ((("request_time",), ("requestTime",)), 1000),
    ):
        raw = _nested_value(value, paths)
        if raw is not None:
            response_time_ms = _number_with_default_unit(raw, multiplier)
            if response_time_ms is not None:
                break
    return LogRecord(
        timestamp=timestamp,
        level=level or _level_for_status(status_code),
        message=message,
        status_code=status_code,
        response_time_ms=response_time_ms,
        source_format="json",
    )


def parse_line(line: str, log_format: str = "auto") -> LogRecord | None:
    """Parse one line, returning ``None`` when it is malformed or unsupported."""
    if log_format not in {"auto", "text", "json", "access"}:
        raise ValueError(f"unsupported format: {log_format}")
    parsers = {
        "text": (_parse_text,),
        "json": (_parse_json,),
        "access": (_parse_access,),
        "auto": (_parse_json, _parse_access, _parse_text),
    }
    clean = line.rstrip("\r\n")
    for parser in parsers[log_format]:
        if log_format == "auto" and parser is _parse_json and not clean.lstrip().startswith("{"):
            continue
        record = parser(clean)
        if record is not None:
            return record
    return None


def parse_lines(lines: Iterable[str], log_format: str = "auto") -> ParseResult:
    """Parse an iterable of lines and count malformed non-empty lines."""
    if log_format not in {"auto", "text", "json", "access"}:
        raise ValueError(f"unsupported format: {log_format}")
    records: list[LogRecord] = []
    total_lines = malformed_lines = empty_lines = 0
    for line in lines:
        total_lines += 1
        if not line.strip():
            empty_lines += 1
            continue
        record = parse_line(line, log_format)
        if record is None:
            malformed_lines += 1
        else:
            records.append(record)
    return ParseResult(records, total_lines, malformed_lines, empty_lines)

