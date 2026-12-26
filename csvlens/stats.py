"""Column summaries for csvlens."""

from collections import Counter
from statistics import mean

from .data import convert


def median(values):
    """Average the middle pair without overflowing their intermediate sum."""
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return mean((ordered[middle - 1], ordered[middle]))


def summarize(data):
    summaries = []
    for name, kind in data.types.items():
        cells = (convert(row[name], kind) for row in data.rows)
        values = [value for value in cells if value is not None]
        counts = Counter(values)
        numeric = bool(values) and kind in ("int", "float")
        summaries.append({
            "column": name,
            "type": kind,
            "count": len(values),
            "nulls": len(data.rows) - len(values),
            "unique": len(counts),
            "min": min(values, default=None),
            "max": max(values, default=None),
            "mean": mean(values) if numeric else None,
            "median": median(values) if numeric else None,
            "top": [{"value": value, "count": count} for value, count in counts.most_common(3)],
        })
    return summaries
