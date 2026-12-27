"""Calendar dates and month-end-aware arithmetic."""

import calendar
import re
from datetime import date


def parse_date(value: str | date) -> date:
    if type(value) is date:
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    raise ValueError("expected a valid date in YYYY-MM-DD format")


def add_months(value: date, months: int, anchor_day: int | None = None) -> date:
    """Preserve month ends, or clamp a specified original day to the new month."""
    current = parse_date(value)
    if type(months) is not int:
        raise ValueError("months must be an integer")
    if anchor_day is None:
        last_day = calendar.monthrange(current.year, current.month)[1]
        anchor_day = 31 if current.day == last_day else current.day
    if type(anchor_day) is not int or not 1 <= anchor_day <= 31:
        raise ValueError("anchor day must be between 1 and 31")
    year, index = divmod(current.year * 12 + current.month - 1 + months, 12)
    if not 1 <= year <= 9999:
        raise ValueError("resulting date out of range")
    month = index + 1
    return date(year, month, min(anchor_day, calendar.monthrange(year, month)[1]))
