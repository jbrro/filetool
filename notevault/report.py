"""Compute date-dependent views from a saved index."""

from collections import Counter
from datetime import date

from .graph import LinkGraph


def open_todos(notes, as_of=None, overdue_only=False):
    today = (as_of or date.today()).isoformat()
    rows = []
    for path, note in notes.items():
        for task in note["todos"]:
            if task["done"]:
                continue
            overdue = task["due"] is not None and task["due"] < today
            if not overdue_only or overdue:
                rows.append({"path": path, **task, "overdue": overdue})
    return sorted(rows, key=lambda row: (row["due"] is None, row["due"], row["path"], row["line"]))


def report(notes, as_of=None):
    today = as_of or date.today()
    tasks = open_todos(notes, today)
    tags = Counter(tag for note in notes.values() for tag in note["tags"])
    graph = LinkGraph(notes)
    return {
        "as_of": today.isoformat(),
        "stats": {
            "notes": len(notes),
            "words": sum(note["words"] for note in notes.values()),
            "tags": len(tags),
            "open_todos": len(tasks),
            "overdue": sum(task["overdue"] for task in tasks),
        },
        "tag_counts": dict(sorted(tags.items())),
        "orphans": graph.orphans,
        "broken_links": graph.broken_links,
    }
