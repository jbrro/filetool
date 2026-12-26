# NoteVault Handoff

## Goal + Acceptance

Build an independent, standard-library-only Markdown index and search CLI in
`notevault/`. Support incremental JSON indexing, ranked Boolean searches,
backlinks, broken links, orphans, statistics and dated todos. Verify every
stage, the examples and the full suite without changing the earlier projects.

## Completed Changes

- `notevault/parser.py` extracts frontmatter, headings, tags, wikilinks and
  tasks. `notevault/index.py` scans recursively and replaces snapshots atomically.
- `notevault/search.py` handles AND/OR groups, phrases, tag/title filters,
  frequency scores, title boosts and context. `notevault/graph.py` resolves
  references. `notevault/report.py` summarizes notes, tags and open tasks.
- `notevault/cli.py` and `notevault/__main__.py` expose `index`, `search`,
  `backlinks`, `report` and `todos` with text or `--json` output. Added seven
  linked notes in `sample_notes/`, `tests/test_notevault.py` and `NOTEVAULT.md`.
- Previous projects remain unchanged: `filetool/` for renaming, deduplication
  and undo (`README.md`); `loglens/` for application and web log analysis
  (`LOGLENS.md`); and `dungeon/` for the seeded Lantern Depths terminal game
  with saves and demos (`DUNGEON.md`). Their tests are still in `tests/`.

## Verification + Real Results

- Baseline: 58 passing tests. Worked through 24 separately checked changes
  covering parsing, storage, graph and date logic, search, CLI and samples.
- `python3 -m unittest tests.test_notevault` — **32 tests in 0.062s; OK**.
- `TMPDIR="$PWD" python3 -m unittest discover -v` — **90 tests in 1.084s; OK**,
  including all 58 previous tests.
- Ran all 11 commands in `NOTEVAULT.md`. The fresh index added seven notes;
  the repeat skipped all seven. `tide AND tag:field` ranked Tide Table (6),
  Shorebirds (2) and Salt Marsh (1). Walk and Shorebirds link to Tide Table.
- On December 26, 2026, the sample report counted 192 words, five distinct
  tags, four open tasks and one overdue (`Tides.md:12`). `Inbox.md` is the
  only orphan and intentionally references the missing `Old Lighthouse`.
- In a temporary 250-note vault, made 25 same-size edits preserving mtime,
  touched 25 other notes and deleted five. The refresh updated 25, skipped
  220 and removed five. All 245 saved records matched a clean rebuild.

## Unfinished / Next

No required work remains. The generated sample index was removed after testing.
Run `python3 -m notevault index sample_notes` before trying searches, and
refresh after edits. `NOTEVAULT.md` has the tested command sequence.

## Constraints / Lessons

- Verified with Python 3.12.3. Temporary data stayed in this workspace. No
  third-party packages, network calls or secrets were needed.
- `.notevault.json` contains the note bodies in plain text. Treat it like the
  notes. Matching mtime, ctime and size skip reads; SHA-256 avoids reparsing
  timestamp-only changes. Queries use the last successful snapshot.
- Parsing intentionally covers a Markdown and frontmatter subset. The graph is
  resolved on demand so a new note can repair an old link without reparsing
  its source. `--as-of YYYY-MM-DD` makes overdue checks repeatable.
