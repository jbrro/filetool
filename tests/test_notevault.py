import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from notevault.cli import main
from notevault.graph import LinkGraph
from notevault.index import INDEX_NAME, build_index, load_index, save_index, scan_markdown
from notevault.parser import parse_frontmatter, parse_note
from notevault.report import open_todos, report
from notevault.search import parse_query, search


class ParserTests(unittest.TestCase):
    def test_todos_with_line_numbers_and_due_dates(self):
        note = parse_note(
            "---\ntitle: Trip\n---\nTODO: Pack due: 2026-01-02\n  - [ ] Walk @due(2026-01-03)\n"
            "- [X] Book 📅 2025-12-20\n* TODO Sail due 2026-02-29\n"
            "- [ ] Check `due:2026-01-04`\n~~~md\nTODO skip\n~~~\nNot a TODO list", "a.md",
        )
        tasks = note["todos"]
        self.assertEqual(tasks[0], {"line": 4, "text": "Pack due: 2026-01-02",
                                    "done": False, "due": "2026-01-02"})
        self.assertEqual([task["due"] for task in tasks],
                         ["2026-01-02", "2026-01-03", "2025-12-20", None, None])
        self.assertEqual([task["done"] for task in tasks], [False, False, True, False, False])

    def test_wikilinks_and_inline_tags(self):
        note = parse_note(
            "---\ntags: [SEA, Field]\n---\n# Port #Sea #north-coast #Trip/Day1 (#été).\n"
            "[[ Map#Beach|see #alias ]] [[sub/Walk.md]] [[Map]] [[#Local]]\n"
            "abc#noise [map](#anchor) `#code [[Code]]` \\#literal\n"
            "```\n[[Skip]] #fake\n```", "port.md",
        )
        self.assertEqual(note["tags"], ["field", "north-coast", "sea", "trip/day1", "été"])
        self.assertEqual(note["links"], ["Map", "sub/Walk.md"])

    def test_headings_title_and_body_word_count(self):
        note = parse_note("---\ntitle: Dawn\n---\n# Pier\n## Long walk ##\nIt's low-tide!\n", "sea.md")
        self.assertEqual(note["title"], "Dawn")
        self.assertEqual(note["headings"], [
            {"level": 1, "text": "Pier", "line": 4},
            {"level": 2, "text": "Long walk", "line": 5},
        ])
        self.assertEqual(note["words"], 5)
        self.assertEqual(parse_note("## Small\n# Big\n", "a.md")["title"], "Big")
        self.assertEqual(parse_note("", "sub/Draft.md")["title"], "Draft")

    def test_fenced_headings_ignored(self):
        text = "````md\n# Example\n```\n# Still code\n````\n~~~\n# More code\n~~~\n# Real"
        self.assertEqual(parse_note(text, "a.md")["headings"], [
            {"level": 1, "text": "Real", "line": 9},
        ])

    def test_frontmatter(self):
        fields, body = parse_frontmatter(
            '---\r\ntitle: "Field: Notes"\r\ndate: 2026-12-26\r\n'
            "tags: [Birds, '#Sea', birds]\r\nother: ignore\r\n---\r\n# Dawn\r\n"
        )
        self.assertEqual(fields, {"title": "Field: Notes", "date": "2026-12-26",
                                  "tags": ["birds", "sea"]})
        self.assertEqual(body, "# Dawn\r\n")

    def test_list_and_plain_tags(self):
        fields, body = parse_frontmatter("---\ntags:\n  - Sea\n  - Birds\ndate: '2026-01-01'\n---")
        self.assertEqual(fields, {"tags": ["birds", "sea"], "date": "2026-01-01"})
        self.assertEqual(body, "")
        self.assertEqual(parse_frontmatter("---\ntags: sky, Sea\n---")[0]["tags"], ["sea", "sky"])

    def test_incomplete_or_noninitial_frontmatter_is_body(self):
        for text in ("---\ntitle: Draft\n", "Hello\n---\ntitle: Story\n---\n"):
            self.assertEqual(parse_frontmatter(text), ({}, text))


class VaultCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path


class SampleTests(VaultCase):
    def test_sample_vault_and_link_repair(self):
        sample = Path(__file__).parent.parent / "sample_notes"
        for path in scan_markdown(sample):
            self.write(path.relative_to(sample), path.read_text(encoding="utf-8"))
        self.assertEqual(build_index(self.root)["added"], 7)
        notes = load_index(self.root)
        rows = search(notes, "tide AND tag:field")
        self.assertEqual([(row["title"], row["score"]) for row in rows], [
            ("Tide Table", 6), ("Shorebirds", 2), ("Salt Marsh", 1),
        ])
        summary = report(notes, date(2026, 12, 26))
        self.assertEqual(summary["stats"], {
            "notes": 7, "words": 192, "tags": 5, "open_todos": 4, "overdue": 1,
        })
        self.assertEqual(summary["orphans"], ["Inbox.md"])
        self.assertEqual(summary["broken_links"], [
            {"source": "Inbox.md", "target": "Old Lighthouse", "reason": "missing"},
        ])
        self.write("Light.md", "# Old Lighthouse\n[[Inbox]]")
        self.assertEqual(build_index(self.root)["skipped"], 7)
        graph = LinkGraph(load_index(self.root))
        self.assertEqual(graph.backlinks["Light.md"], ["Inbox.md"])
        self.assertEqual(graph.broken_links, [])
        self.assertEqual(graph.orphans, [])


class SearchTests(unittest.TestCase):
    def test_snippet_stays_within_matching_paragraph(self):
        text = "# Walk\r\n\r\nLow tide reveals the\r\nsandbar.\r\n\r\nTODO: Plan"
        notes = {"walk.md": parse_note(text, "walk.md")}
        self.assertEqual(search(notes, "tide")[0]["snippet"], "Low tide reveals the sandbar.")

    def test_snippet_uses_matching_branch_and_preserves_case(self):
        text = "Noise " + "before " * 30 + "near\nNeedle\tcontext " + "after " * 30
        notes = {"long.md": parse_note(text, "long.md")}
        row, = search(notes, "noise tag:absent OR needle")
        self.assertEqual(row["score"], 1)
        self.assertIn("near Needle context", row["snippet"])
        self.assertTrue(row["snippet"].startswith("…"))
        self.assertTrue(row["snippet"].endswith("…"))
        self.assertEqual(search(self.notes, "title:guide")[0]["snippet"], "Map")

    def setUp(self):
        self.notes = {
            "Bay.md": parse_note("---\ntitle: Tide Guide\ntags: SEA\n---\nMap", "Bay.md"),
            "Dock.md": parse_note("Tide, tide and TIDE. A map. #sea", "Dock.md"),
            "Fog.md": parse_note("Low\ntide and fog. #weather", "Fog.md"),
            "Old.md": parse_note("Tides in a fog. #weather", "Old.md"),
        }

    def test_frequency_title_boost_and_whole_words(self):
        rows = search(self.notes, "Tide")
        self.assertEqual([(row["path"], row["score"]) for row in rows],
                         [("Bay.md", 4), ("Dock.md", 3), ("Fog.md", 1)])
        self.assertEqual(search(self.notes, "tide OR tide"), rows)
        self.assertEqual(search(self.notes, "missing"), [])

    def test_and_or_filters_phrases_and_stable_ties(self):
        def paths(query):
            return [row["path"] for row in search(self.notes, query)]

        self.assertEqual(paths("tide map AND tag:Sea"), ["Bay.md", "Dock.md"])
        self.assertEqual(paths("title:guide tag:#SEA"), ["Bay.md"])
        self.assertEqual(paths('"low tide" OR map title:dock'), ["Dock.md", "Fog.md"])
        self.assertEqual(paths("tag:weather OR tide tag:unknown"), ["Fog.md", "Old.md"])
        self.assertEqual(paths("tag:wea"), [])

    def test_boolean_query_groups_and_quotes(self):
        groups = parse_query('Tide and tag:#Coast OR title:"Deep Sea" sailor\'s "low tide"')
        self.assertEqual(groups, [
            [("text", "tide"), ("tag", "coast")],
            [("title", "deep sea"), ("text", "sailor's"), ("text", "low tide")],
        ])

    def test_invalid_query(self):
        for query in ("", "OR fog", "fog AND", "tide AND OR fog", "tag:", 'title:"', '""'):
            with self.subTest(query=query), self.assertRaises(ValueError):
                parse_query(query)


class CliTests(VaultCase):
    def cli(self, command, *args, status=0):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            result = main([command, str(self.root), *args])
        self.assertEqual(result, status, err.getvalue())
        if status:
            self.assertEqual(out.getvalue(), "")
            return err.getvalue()
        self.assertEqual(err.getvalue(), "")
        return out.getvalue()

    def test_index_json_and_text(self):
        self.write("Notes.md", "# Notes")
        summary = json.loads(self.cli("index", "--json"))
        self.assertEqual(summary["added"], 1)
        self.assertIn("1 skipped", self.cli("index"))

    def test_search_json_and_snapshot(self):
        path = self.write("Sea.md", "# Coast\nHarbor #trip")
        self.cli("index")
        path.unlink()
        row, = json.loads(self.cli("search", "Harbor", "AND", "tag:trip", "--json"))
        self.assertEqual(row["title"], "Coast")
        self.assertIn("Harbor", row["snippet"])
        self.assertIn("Coast (Sea.md)", self.cli("search", 'title:"coast"'))
        self.assertIn("No matching", self.cli("search", "none"))
        self.assertIn("term", self.cli("search", "Harbor OR", status=1))

    def test_missing_index(self):
        self.assertIn("index", self.cli("search", "abc", status=1))
        self.assertFalse((self.root / INDEX_NAME).exists())

    def test_backlinks_target_and_all(self):
        self.write("Beach.md", "[[Dock]]")
        self.write("dir/Dock.md", "# Old Pier")
        self.cli("index")
        target = json.loads(self.cli("backlinks", "Old Pier", "--json"))
        self.assertEqual(target, {"dir/Dock.md": ["Beach.md"]})
        self.assertEqual(json.loads(self.cli("backlinks", "--json", "Old Pier")), target)
        self.assertEqual(json.loads(self.cli("backlinks", "--json")), {"Beach.md": [], **target})
        self.assertIn("dir/Dock.md <- Beach.md", self.cli("backlinks"))
        self.assertIn("unknown note", self.cli("backlinks", "missing", status=1))

    def test_invalid_reference_date(self):
        errors = StringIO()
        with redirect_stderr(errors), self.assertRaises(SystemExit) as exit_request:
            main(["todos", str(self.root), "--as-of", "2026-02-30"])
        self.assertEqual(exit_request.exception.code, 2)
        self.assertIn("valid date (YYYY-MM-DD)", errors.getvalue())

    def test_todos_and_report_json_and_text(self):
        self.write("Dock.md", "[[No boat]]\nTODO: Rest due:2026-01-02\n- [ ] Pack\n- [x] Find dock")
        self.cli("index")
        reference = ["--as-of", "2026-01-03"]
        summary = json.loads(self.cli("report", *reference, "--json"))
        self.assertEqual(summary["stats"]["open_todos"], 2)
        self.assertEqual(summary["stats"]["overdue"], 1)
        self.assertIn("Dock.md -> [[No boat]] (missing)", self.cli("report", *reference))
        task, = json.loads(self.cli("todos", *reference, "--overdue", "--json"))
        self.assertEqual((task["path"], task["line"], task["overdue"]), ("Dock.md", 2, True))
        self.assertIn("Dock.md:3  Pack", self.cli("todos", *reference))
        self.assertIn("No matching", self.cli("todos", "--as-of", "2026-01-02", "--overdue"))


class ReportTests(unittest.TestCase):
    def test_report_stats_and_tag_counts(self):
        notes = {
            "A.md": parse_note("---\ntags: sea, waves\n---\n#sea [[B]]", "A.md"),
            "B.md": parse_note("#Sea\nTODO Swim due:2025-01-01", "B.md"),
        }
        summary = report(notes, date(2026, 1, 1))
        self.assertEqual(summary["stats"], {
            "notes": 2, "words": 7, "tags": 2, "open_todos": 1, "overdue": 1,
        })
        self.assertEqual(summary["tag_counts"], {"sea": 2, "waves": 1})
        self.assertEqual(summary["orphans"], ["A.md"])
        self.assertEqual(summary["broken_links"], [])
        self.assertEqual(sum(report({})["stats"].values()), 0)

    def test_overdue_excludes_today_completed_and_undated(self):
        notes = {
            "B.md": parse_note("TODO Pack\n- [ ] Map due:2026-01-01\n- [X] Pass due:2025-12-01", "B.md"),
            "A.md": parse_note("- [ ] Boat due:2025-12-31\nTODO: Rest due:2026-01-02", "A.md"),
        }
        today = date(2026, 1, 1)
        tasks = open_todos(notes, today)
        self.assertEqual([task["due"] for task in tasks], ["2025-12-31", "2026-01-01", "2026-01-02", None])
        self.assertEqual([task["overdue"] for task in tasks], [True, False, False, False])
        self.assertEqual(open_todos(notes, today, overdue_only=True), tasks[:1])
        self.assertEqual(len(open_todos(notes, date(2026, 1, 3), overdue_only=True)), 3)


class GraphTests(unittest.TestCase):
    def test_backlinks_broken_links_and_self_links(self):
        bodies = {
            "Deck.md": "[[Pier#Side|dock]] [[Pier.md]] [[Lost]] [[Sea]]",
            "Pier.md": "# Jetty\n[[Deck]]",
            "north/Sea.md": "[[Jetty]]",
            "south/Sea.md": "[[./Sea]]",
        }
        graph = LinkGraph({path: parse_note(body, path) for path, body in bodies.items()})
        self.assertEqual(graph.backlinks_for("jetty"), {"Pier.md": ["Deck.md", "north/Sea.md"]})
        self.assertEqual(graph.backlinks_for()["Deck.md"], ["Pier.md"])
        self.assertEqual(graph.orphans, ["north/Sea.md", "south/Sea.md"])
        self.assertEqual(graph.broken_links, [
            {"source": "Deck.md", "target": "Lost", "reason": "missing"},
            {"source": "Deck.md", "target": "Sea", "reason": "ambiguous"},
        ])
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            graph.backlinks_for("Sea")
        with self.assertRaisesRegex(ValueError, "unknown"):
            graph.backlinks_for("Lost")

    def test_paths_titles_and_ambiguous_names(self):
        graph = LinkGraph({
            "North/Sea.md": parse_note("# Cold Water", "North/Sea.md"),
            "South/Sea.md": parse_note("# Warm Water", "South/Sea.md"),
            "Home.md": parse_note("", "Home.md"),
        })
        self.assertEqual(graph.candidates("SEA"), {"North/Sea.md", "South/Sea.md"})
        for target in ("south/sea.MD", "/South/Sea", "Warm Water", "./Sea"):
            self.assertEqual(graph.candidates(target, "South/Pier.md"), {"South/Sea.md"})
        self.assertEqual(graph.candidates("../Home", "South/Pier.md"), {"Home.md"})
        self.assertEqual(graph.candidates("../Home", "Top.md"), set())
        self.assertEqual(graph.candidates("unknown"), set())


class IndexTests(VaultCase):
    def test_damaged_index_not_overwritten(self):
        for content in ("not JSON", '{"version": 1, "notes": {"file.md": {}}}'):
            path = self.write(INDEX_NAME, content)
            with self.assertRaisesRegex(ValueError, "index"):
                build_index(self.root)
            self.assertEqual(path.read_text(encoding="utf-8"), content)

    def test_incremental_skip_and_timestamp_only_change(self):
        path = self.write("test.md", "Body")
        build_index(self.root)
        previous = load_index(self.root)["test.md"]
        with patch("notevault.index.parse_note") as parse, patch("notevault.index.save_index") as save:
            with patch.object(Path, "read_bytes") as read:
                self.assertEqual(build_index(self.root)["skipped"], 1)
                read.assert_not_called()
            save.assert_not_called()
            stamp = previous["stamp"]["mtime_ns"] + 2_000_000_000
            os.utime(path, ns=(stamp, stamp))
            self.assertEqual(build_index(self.root)["skipped"], 1)
            parse.assert_not_called()
            save.assert_called_once()
            refreshed = save.call_args.args[1]["test.md"]
            self.assertEqual(refreshed["stamp"]["mtime_ns"], stamp)
            self.assertEqual(refreshed["sha256"], previous["sha256"])

    def test_edit_preserving_mtime(self):
        path = self.write("test.md", "old")
        build_index(self.root)
        stamp = path.stat().st_mtime_ns
        self.write("test.md", "new content")
        os.utime(path, ns=(stamp, stamp))
        self.assertEqual(build_index(self.root)["updated"], 1)
        self.assertEqual(load_index(self.root)["test.md"]["body"], "new content")

    def test_build_refresh_and_remove(self):
        self.assertEqual(build_index(self.root)["notes"], 0)
        first = self.write("Old.md", "old")
        second = self.write("dir/New.md", "\ufeff# Été\n")
        self.assertEqual(build_index(self.root), {
            "notes": 2, "added": 2, "updated": 0, "skipped": 0, "removed": 0,
        })
        note = load_index(self.root)["dir/New.md"]
        self.assertEqual(note["title"], "Été")
        self.assertEqual(note["stamp"]["mtime_ns"], second.stat().st_mtime_ns)
        self.assertEqual(len(note["sha256"]), 64)
        first.unlink()
        self.write("dir/New.md", "now changed")
        self.assertEqual(build_index(self.root), {
            "notes": 1, "added": 0, "updated": 1, "skipped": 0, "removed": 1,
        })
        self.assertEqual(list(load_index(self.root)), ["dir/New.md"])

    def test_bad_encoding_keeps_previous_snapshot(self):
        self.write("ok.md", "OK")
        build_index(self.root)
        before = load_index(self.root)
        (self.root / "bad.md").write_bytes(b"\xff")
        with self.assertRaisesRegex(ValueError, "bad.md"):
            build_index(self.root)
        self.assertEqual(load_index(self.root), before)

    def test_index_round_trip_and_failed_write(self):
        path = self.root / INDEX_NAME
        with self.assertRaises(FileNotFoundError):
            load_index(self.root)
        save_index(path, {})
        self.assertEqual(load_index(self.root), {})
        with self.assertRaises(TypeError):
            save_index(path, {"bad.md": object()})
        self.assertEqual(load_index(self.root), {})
        self.assertEqual(list(self.root.iterdir()), [path])

    def test_reject_unknown_index_and_symlink(self):
        path = self.write(INDEX_NAME, '{"version": 2, "notes": {}}')
        with self.assertRaises(ValueError):
            load_index(self.root)
        path.unlink()
        path.symlink_to(self.write("note.md", "text"))
        with self.assertRaisesRegex(ValueError, "symlink"):
            load_index(self.root)

    def test_recursive_markdown_scan(self):
        paths = [self.write(name, "") for name in ("Main.md", "deep/Sea.MD", "deep/sub/Trip.md")]
        for name in ("image.png", "stuff.md.txt", ".private.md", ".archive/test.md"):
            self.write(name, "")
        (self.root / "other.md").symlink_to(paths[0])
        (self.root / "loop").symlink_to(self.root, target_is_directory=True)
        self.assertEqual(list(scan_markdown(self.root)), paths)
        with self.assertRaises(ValueError):
            list(scan_markdown(paths[0]))
