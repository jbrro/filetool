# Project Handoff

## Completed Projects

- `filetool/` — local batch rename, duplicate quarantine and undo; `README.md`.
- `loglens/` — application and web-log parsing, statistics and reports; `LOGLENS.md`.
- `dungeon/` — seeded Lantern Depths game, saves, rendering and demos; `DUNGEON.md`.
- `notevault/` — incremental Markdown index, ranked search, backlinks, reports and
  dated todos; `NOTEVAULT.md` and `sample_notes/`.
- `csvlens/` — CSV/TSV detection, typed filters, statistics, sorting and table/JSON/CSV
  output; `CSVLENS.md` and `sample_people.csv`.
- `snapvault/` — atomic object storage, incremental snapshots, safe restore, verify and
  preview-first retention/GC; `SNAPVAULT.md`.
- `subwatch/` — local subscription/free-trial tracking with validated JSON storage,
  Decimal pricing, due alerts, anchored date advancement, reports, ICS and CSV; `SUBWATCH.md`.

The repository
uses Python 3.10+ and the standard library only.

## Verification

- Before SubWatch, the existing suite had **141 passing tests**.
- SubWatch adds `tests/test_subwatch.py` with **30 passing tests** covering core date
  math, leap years, month ends, money validation, corrupt DB safety, CLI behavior,
  reports, ICS escaping, CSV round trips and all-or-nothing import errors.
- December 27, 2026 (Asia/Shanghai), Python 3.12.3: `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -v`
  ran **171 tests, all passed**: the 141-test baseline plus 30 SubWatch tests.
- `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests.test_subwatch -v` ran **30 passed**
  after the final CSV portability and integer-validation cleanups.
- Ran a real workspace-local CLI scenario with **13 commands**: two adds, list, due,
  JSON report, advance, ICS export, CSV export, CSV import into a second DB, cancel,
  list-all, a no-op due check, and remove. All 13 returned exit 0; ICS had 47 lines
  and CSV had 3 lines. A separate real due-today command returned exit **1** and printed
  `DUE TODAY RENEWS`. Temporary files were cleaned up.
- `git diff --check` passed. No network, commit, push, or files outside this workspace
  were used.

## Design Notes

- SubWatch stores the next date exactly as saved. `list`, `due` and `report` never
  silently auto-advance an overdue subscription; use `advance NAME` after a known
  charge. Monthly, quarterly and yearly records keep an anchor day so a clamped
  month-end can return to the original day.
- `due` includes events on the `as-of + within` boundary and all overdue events.
  It returns exit **1** for any overdue or due-today event, and **0** otherwise.
  CLI syntax errors return **2**; file, database and business errors return **1**.
- Report totals are active-only, grouped by currency with no FX conversion. Weekly
  uses 52 weeks/year, quarterly uses 4 periods/year, and totals round to cents.
- ICS exports one renewal event per active subscription plus a second trial-end event
  when present. UIDs derive from the stored subscription ID; existing files require
  `--force`. CSV import validates every row before one atomic DB write.

## Constraints and Lessons

- Keep source, repository, restore destination and temporary test trees separate.
  `snapvault` content is plaintext, hashes every source file, and is not a live
  filesystem snapshot. Verify before pruning; destructive flags require full names.
- `restore --force` merges regular files and does not clear unrelated files.
  Staging needs enough free space, and replacements are atomic per file rather than
  atomic for the whole directory.
- `csvlens` infers from the full UTF-8 input; use `--delimiter` for ambiguous files.
  `notevault` indexes plain-text note bodies, so treat its `.notevault.json` as
  source data. Dated `--as-of` options keep overdue checks repeatable.
- SubWatch's DB writes use a same-directory temporary file plus rename. Never repair a
  corrupt DB by overwriting it automatically; inspect or restore the original first.
