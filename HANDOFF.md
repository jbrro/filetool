# Project Handoff

## StreakLine — December 29, 2026

**Goal:** keep habit reminders, schedules, streak history and portable data
available offline without accounts, subscriptions or habit limits. Run
`python3 -m streakline --help` from the repository root. Python 3.10+,
standard library only.

### Files and behavior

- `streakline/__init__.py`, `streakline/__main__.py` and `streakline/cli.py`
  provide the module entry point, habit management, guarded deletion, dated
  checks/skips and corrections, reports, CSV transfer and sample generation.
  `--db`, `--today` and `--json` work before or after the command.
- `streakline/models.py` validates schedules, weekly targets and unique daily
  entries and supplies four sample habits. `streakline/reports.py` scores
  scheduled days or ISO weeks, reports current and best streaks and 7/30/90-day
  and all-time rates, and builds reminders, history and ASCII calendars.
- `streakline/storage.py` validates version 1 JSON and complete CSV batches
  before same-directory atomic replacement. Exports preserve notes, archives,
  counts, skips and the next-ID counter, even after deleting high IDs.
- `tests/test_streakline.py` covers the tool. `STREAKLINE.md` contains commands,
  scoring rules, CSV schema and a reproducible Bash demo. `README.md` lists the
  tool and new total. No earlier tools, tests or CI workflows changed.

### Verification

Python 3.12.3, `TMPDIR` set to the workspace root and `PYTHONDONTWRITEBYTECODE=1`:

- `python3 -m unittest tests.test_streakline`: **67/67 passed**.
- `python3 -m unittest discover`: **480/480 passed** (413 prior + 67 StreakLine),
  no failures, errors or skips.
- `python3 -m streakline --help` succeeded. Replayed the Bash block extracted
  from `STREAKLINE.md`: **31 stdout lines (1,148 bytes)** matched exactly,
  stderr was empty and both `cmp` checks passed for the five-habit JSON and
  CSV round trip. Separately imported and re-exported the guide's example CSV
  byte-for-byte with standard CSV line endings.

### Constraints and next steps

- Default `./streakline.json`; plaintext, one writer at a time. Keep backups.
  Import appends, rejecting the whole batch on duplicate IDs or case-insensitive
  names. `sample --force` never replaces a corrupt database.
- `today` is an on-demand reminder, not a notification service. Schedule it
  locally if desired. Archive hides habits without pausing scoring. Schedule
  edits rescore past entries. Weekly counts sum Monday–Sunday; an unmet closed
  week with a skip is excused. Open periods do not break streaks.
- No outstanding acceptance work. Rerun both suites and compare the guide demo
  after changing scoring, output formatting or storage.

---

## ShelfLife — December 29, 2026

**Goal:** track food expiry, low stock and waste offline without an account,
subscription or item cap. Run `python3 -m shelflife --help` from the workspace
root. Python 3.10+, standard library only.

### Files and behavior

- `shelflife/__init__.py`, `shelflife/__main__.py` and `shelflife/cli.py`
  provide the package, entry point, inventory commands, text and JSON reports,
  CSV import/export and guarded sample generation. `--today` overrides the
  local date for reports and default entry dates.
- `shelflife/models.py` handles decimal balances, opening dates, consumption
  events and a fixed six-item sample. The earlier of printed expiry and the
  opening deadline wins. The final event sets a finished batch's status.
- `shelflife/reports.py` ranks active stock, groups expiry dates, suggests
  purchases and summarizes used and wasted quantities by unit and prorated
  value for the last 30 days, 90 days and all time.
- `shelflife/storage.py` validates versioned JSON and complete CSV batches
  before atomic replacement. `tests/test_shelflife.py` covers the new tool.
  `SHELFLIFE.md` documents commands, CSV format and a reproducible demo;
  `README.md` lists the tool and updated test count. No prior tools or tests
  changed.

### Verification

Python 3.12.3, with `TMPDIR` set to the workspace root:

- `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests.test_shelflife`:
  **56/56 passed**.
- `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover`:
  **413/413 passed** (357 prior + 56 ShelfLife), no failures, errors or skips.
- Ran module help and exercised add, open, update, partial and full use/waste,
  list, show, expiring, use-first, shopping, stats, CSV, delete and sample in
  temporary inventories. Replayed the Bash block extracted from `SHELFLIFE.md`:
  all **39 stdout lines** matched exactly, stderr was empty, and `cmp` confirmed
  a byte-identical four-item CSV round trip including consumption history.

### Constraints and next steps

- Default `./shelflife.json`; plaintext, one writer and one currency per file.
  Keep JSON backups to preserve the next-ID counter. CSV import appends and
  rejects duplicate IDs. `sample --force` never replaces a corrupt database.
- Stock counts reflect the current file, not a historical reconstruction.
  Shopping uses per-batch thresholds plus names finished in the last 30 days
  with no active batch anywhere. Unpriced items count only toward quantities.
- No outstanding acceptance work. Rerun both test commands and the guide demo
  after changes, especially to dates, rounding, storage or report formatting.

---

## IronLog — December 27, 2026

**Goal:** keep workout history, progression and personal records available
locally without an account or subscription. Run `python3 -m ironlog --help`
from the workspace root. Python 3.10+, standard library only.

### Files and behavior

- `ironlog/__init__.py`, `ironlog/__main__.py` and `ironlog/cli.py` provide
  the package, entry point, text and JSON output, add/list/show/delete,
  history, pr, stats, CSV import/export and guarded sample generation.
- `ironlog/models.py` validates dates, names, sets and RPE, converts pounds
  to decimal kg, calculates Epley estimates and supplies fixed sample data.
  `ironlog/reports.py` groups exercises, identifies winning sets and computes
  totals through an inclusive cutoff plus Monday-starting weekly volume.
- `ironlog/storage.py` validates versioned JSON and all CSV rows before a
  same-directory atomic save. `tests/test_ironlog.py` covers the new tool.
  `IRONLOG.md` includes command usage, the CSV schema and a reproducible demo.
  No prior tool code or tests changed.

### Verification

Python 3.12.3, with `TMPDIR` set to the workspace root:

- `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests.test_ironlog`:
  **48/48 passed**.
- `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover`:
  **357/357 passed** (309 prior + 48 IronLog), no failures, errors or skips.
- Ran the module help and exercised mixed-unit logging, filtering, records,
  stats, deletion and sample replacement. Replayed the Bash block extracted
  from `IRONLOG.md`: all **28 stdout lines** matched exactly, stderr was empty,
  and `cmp` confirmed a byte-identical three-session CSV round trip.

### Constraints and next steps

- Default `./ironlog.json`; use `--db PATH` to select a log. Plaintext,
  one writer at a time. A session represents one exercise. Weights are stored
  in kg, not the original input unit. `--weeks` affects only weekly totals.
- Back up JSON to retain the next-ID counter. CSV import appends; duplicate
  explicit IDs reject the whole batch. Blank IDs allocate new entries, not
  deduplication. `sample --force` replaces a valid log, never a corrupt one.
- No outstanding acceptance work. For future changes, rerun the demo and
  both test commands. If multi-exercise workouts are needed, consider a
  grouping ID while preserving existing session IDs and CSV compatibility.

---

**December 27, 2026 — LedgerLens phases 1–3 complete.** Python 3.12.3,
**309 tests passed**, no failures, errors or skips. Run commands from the
workspace root with `python3` (Python 3.10+; standard library only).

## LedgerLens goal and acceptance

Deliver a local, currency-aware double-entry CLI, preserving older ledgers,
balanced postings, atomic saves and repeatable import/generation. The complete
command guide and a self-cleaning, reproducible demo are in `LEDGERLENS.md`.

| Phase | Accepted behavior | Tests |
| --- | --- | ---: |
| 1 | Create/load a ledger, manage hierarchical accounts, enter transfers and splits balanced per currency, list/show/void, inspect balances and running registers. | 49 |
| 2 | Map CSV columns, preview, deduplicate and categorize by ordered regex rules; track monthly budgets and carryover; preview and generate anchored schedules idempotently; read v1 files. | 37 |
| 3 | Text and JSON for income statement, balance sheet, cashflow, spending bars, top payees and tags; clear/reconcile; 1–12 month forecast; CSV and JSON round trips; guarded sample generation. | 52 |

Phase 3 exceeds the original 35-test target. The 257 pre-phase-3 cases remain
in the suite. No tests were deleted.

## Files and changes

- Phase 1 foundations: `ledgerlens/__main__.py`, `ledgerlens/models.py`,
  `ledgerlens/dates.py`, `ledgerlens/money.py`, `ledgerlens/ledger.py` and
  `ledgerlens/storage.py`. Phase 2 adds `ledgerlens/importers.py`,
  `ledgerlens/rules.py`, `ledgerlens/budgets.py` and `ledgerlens/recurring.py`.
  Phase 3 adds `ledgerlens/reports.py`, `ledgerlens/reconcile.py`,
  `ledgerlens/forecast.py`, `ledgerlens/exporters.py` and `ledgerlens/sample.py`.
  `ledgerlens/cli.py` routes all three phases.
- **Changed in this pass:** `ledgerlens/cli.py` normalizes report aliases,
  prints all balance-sheet groups, reports the actual initialized schema and
  blocks exports to the source ledger. `ledgerlens/reports.py` enforces the
  inclusive cashflow cutoff and currency selection and draws bars only for
  positive net spending. `ledgerlens/forecast.py` uses direct balances so a
  registered parent and its child don't both project the child's funds.
- `ledgerlens/storage.py`, `ledgerlens/exporters.py` and `ledgerlens/sample.py`
  share the snapshot schema and atomic writer. Old `2.0` files still load;
  saves and exports use integer `2`. Force-replacing a sample or export no
  longer unlinks or truncates the previous file before a successful write.
- `ledgerlens/ledger.py`, `ledgerlens/exporters.py` and `ledgerlens/importers.py`
  use register movements for currency-aware CSV export and duplicate detection,
  including split postings and descendants. A requested currency column must
  exist. Void history is checked for duplicates but never exported to CSV.
- `tests/test_ledgerlens.py` checks the actual initialized version, integer
  serialization and rejection of a future schema rather than rejecting the
  current one. `tests/test_ledgerlens3.py` adds nine regression cases.
  `tests/test_ledgerlens2.py` is unchanged. `LEDGERLENS.md` and `HANDOFF.md`
  document the workflows and verification.

## Verification

- Before edits, `python3 -m unittest discover` and a repeat with
  `PYTHONHASHSEED=1` both passed **300/300**. The reported single failure did
  not reproduce. Targeted checks did reproduce valid v2 snapshots being
  rejected, broken aliases, cashflow leaking later dates and other currencies,
  duplicated split CSV movements, and unsafe replacement on write failure.
- `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests.test_ledgerlens3`:
  **52/52**. `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests.test_ledgerlens tests.test_ledgerlens2 tests.test_ledgerlens3`:
  **138/138**. `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover`:
  **309/309** (171 prior projects + 138 LedgerLens).
- Replayed the 18-command script in `LEDGERLENS.md` from a workspace-local
  temporary directory. All **56 stdout lines** matched the guide exactly.
  The 23-transaction sample produced **8453.75 USD** net income and
  **13453.75 USD** net worth. All six reports and a two-month forecast ran.
- Checking exported **20** CSV rows, not 23: three purchases post directly to
  the card. A fresh ledger imported 20, then skipped all 20; checking matched
  **12002.25 USD**. The full JSON snapshot matched the source byte for byte.
  Reopening it as `--db` and reimporting CSV skipped 20. March's four budget
  rows included Food: **803.60** available, **102.10** spent, **701.50** left.
- A second CLI scenario checked all six JSON reports, a 12-month forecast,
  rejection of 0 and 13 months, overwrite and symlink guards, both round trips,
  and clearing a pending 2.25 USD purchase twice. Reconciliation changed from
  **−2.25** to **0.00**; clearing a void failed. Temporary directories were
  cleaned up. No network, external packages or Git operations were used.

## Constraints and dead ends

- The ledger is unencrypted. Keep backups, use one writer at a time and never
  repair an invalid ledger by overwriting it. `sample PATH --force` replaces
  the entire named file; it does not populate `--db` incrementally.
- A stale phase-1 test treated version 2 as unsupported. Encoding `2.0` to
  distinguish a ledger with transactions but no phase-2 data made correct
  integer v2 files unreadable. Empty optional collections are valid; keep
  testing future versions and invalid structures instead.
- No FX conversion. Reports keep signed postings separate by currency.
  Liability credits are negative; net worth is assets plus liabilities.
  Reconciliation compares statement minus cleared balance, not all activity.
- CSV is for account movements, not backups. Use `--currency-col currency`;
  identical rows collapse by design. It cannot reconstruct splits, IDs, voids,
  tags, rules, budgets or schedules. Open JSON exports as ledgers instead.
- Forecasting uses the preceding calendar months, excluding the as-of month
  and pure asset transfers, plus scheduled activity. Opening balances and past
  recurring expenses can skew the average. The projection never generates entries.
- Sample amounts, dates and schedule IDs are stable; transaction and rule IDs
  vary. Compare snapshots from the same run, not separate sample creations.

## Next steps

No phase-3 acceptance work remains. For future changes, rerun the guide demo
and discovery. If requested, consider an alternative forecast baseline that
excludes one-off openings and previously generated recurring transactions, or
an explicit policy for indistinguishable same-day bank charges. Don't change
the existing deduplication policy silently.

## Prior projects (171 tests)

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

### Prior operational notes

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

### Deferred workspace housekeeping

The earlier README index draft (`~/workspace/proactivity/filetool-readme-draft.md`)
predates LedgerLens. If that separate task resumes, include all eight projects,
refresh the test count and handle bytecode exclusions together. No README or
repository housekeeping changes were made in this pass.

## 待办（2026-12-29 凌晨推送）
- 把 ~/workspace/proactivity/filetool-ci-tests.yml 作为 .github/workflows/tests.yml 一起推送（su 已确认）。
