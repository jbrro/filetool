"""Text and JSON reporting for loglens."""

from __future__ import annotations

import json

from .stats import LogStats


def render_json(stats: LogStats) -> str:
    """Render statistics as formatted JSON."""
    return json.dumps(stats.to_dict(), indent=2, sort_keys=True)


def _number(value: float | None) -> str:
    if value is None:
        return "n/a"
    return f"{value:.3f}".rstrip("0").rstrip(".")


def render_text(stats: LogStats) -> str:
    """Render statistics as a compact human-readable report."""
    lines = [
        "Loglens report",
        f"Lines: {stats.total_lines} total, {stats.parsed_lines} parsed, "
        f"{stats.malformed_lines} malformed, {stats.empty_lines} empty",
        "",
        "Levels:",
    ]
    if stats.by_level:
        lines.extend(f"  {level}: {count}" for level, count in stats.by_level.items())
    else:
        lines.append("  (none)")

    lines.extend(["", "By hour:"])
    if stats.by_hour:
        lines.extend(f"  {hour}: {count}" for hour, count in stats.by_hour.items())
    else:
        lines.append("  (none)")

    lines.extend(["", "Top errors:"])
    if stats.top_errors:
        lines.extend(f"  {item['count']}x {item['message']}" for item in stats.top_errors)
    else:
        lines.append("  (none)")

    lines.extend(["", "Status codes:"])
    if stats.status_codes:
        lines.extend(f"  {code}: {count}" for code, count in stats.status_codes.items())
    else:
        lines.append("  (none)")

    percentiles = stats.response_time_percentiles
    lines.extend(
        [
            "",
            "Response time (ms): "
            f"p50={_number(percentiles['p50'])}, "
            f"p90={_number(percentiles['p90'])}, "
            f"p99={_number(percentiles['p99'])}",
            f"Error rate: {stats.error_rate:.2%} ({stats.error_count}/{stats.parsed_lines})",
        ]
    )
    return "\n".join(lines)


def render(stats: LogStats, as_json: bool = False) -> str:
    """Render a report in the requested output format."""
    return render_json(stats) if as_json else render_text(stats)

