# Project Handoff

## RecallDeck — December 30, 2026

**Goal:** study flashcards locally without accounts, subscriptions, energy
limits or streaks. Run `python3 -m recalldeck --help` from the repository
root. Python 3.10+, standard library only.

**Files and behavior**

- `recalldeck/__init__.py`, `recalldeck/__main__.py` and `recalldeck/cli.py`
  provide card management, filtered prompts, batch grading and dry runs,
  reports, sample data and CSV commands. `--db`, `--today` and `--json`
  work before or after the command.
- `recalldeck/models.py` validates cards and reviews and computes retention
  and forecasts. `recalldeck/srs.py` schedules grades 0–5 using explicit dates.
  `recalldeck/storage.py` checks version 1 JSON and CSV, replays history to
  validate schedules and atomically replaces files from the same directory.
- `tests/test_recalldeck.py` covers the tool. `RECALLDECK.md` documents the
  commands, grading rules, reports, CSV schema and reproducible Bash demo.
  `README.md` lists the tool and updated count. Removed the shelved CI todo
  from this handoff; no other tools, minigame or CI files changed.

**Verification:** Python 3.12.3, `PYTHONDONTWRITEBYTECODE=1`, `TMPDIR` set
to the workspace root.

- `python3 -m unittest tests.test_recalldeck`: **68/68 passed**.
- `python3 -m unittest discover`: **548/548 passed** (480 prior + 68 new).
  An intervening run reported a file changing during SnapVault's multiblock
  backup test. That test passed in isolation and the full rerun passed without
  changes to SnapVault.
- Replayed the Bash block extracted from `RECALLDECK.md`: **30 stdout lines
  (1,259 bytes)** matched exactly, stderr was empty and both JSON and CSV
  `cmp` checks passed. The guide's example CSV also round-tripped byte for
  byte with standard CRLF endings.

**Constraints:** `./recalldeck.json` is plaintext. Keep backups and use one
writer at a time. `sample --force` replaces only valid databases. Imports
append complete cards and histories; ID collisions reject the entire batch.
Suspension preserves the schedule but excludes the card from the queue and
forecasts. Retention counts graded reviews through the cutoff, not cards.

---

## 风铃合鸣 — Ten stages, mock rewards and daily challenge — December 30, 2026

**Goal and acceptance:** expand the offline prototype without changing the
first stage, merge scoring, wind rules or mobile rendering optimizations. Open
`minigame/index.html` directly. The red flag opens stage selection; the calendar
opens the daily challenge. The three requested flows passed local acceptance:

- **Campaign:** ten stages, 20 → 16 moves, gold × 2 → cleansing bells × 4
  (金铃 → 玉铃 → 涤尘铃), 3,000 → 9,600 points. Legal opening taps fall from
  29 to 12. `bell.cleared` persists unlocks. Wins advance on request; stage 10
  loops to stage 1 without relocking anything. Reload opens the highest
  unlocked stage, not a partially played campaign board.
- **Rewards:** after the two free winds, `wind` adds one charge; `revive` adds
  five moves on the lost board; `double` doubles the winning settlement for
  best score and sharing, not the engine score. Each is independent and limited
  to once per run. All use the same five-second foreground-only mock. Early
  close or Esc grants nothing and permits retry. No SDK or ad requests.
- **Daily and sharing:** local `YYYY-MM-DD` seeds one 18-move run. Reach the
  daily score and a chain of 5 or 6 actual merge segments in a single turn.
  `bell.daily` restores the board, results and reward flags for that date.
  Pause and result screens offer copyable stage/date, score and longest chain;
  clipboard denial falls back to manual selection. Nothing is sent.

**Files:** `minigame/index.html` (engine, UI and persistence),
`minigame/test.mjs` (regressions and simulations), `minigame/README.md`
(stage table, replay and WeChat migration boundaries), and this entry in
`HANDOFF.md`. Acceptance clarified the README's daily `maxChain` argument,
stage-1 replay prerequisite, storage format and ad cancellation/retry flow.
No other tool changed.

**Verification**

- Reran `node minigame/test.mjs`: **18/18 passed**. All seven fields of all
  ten README rows matched the engine. Seed 42 cleared every stage by taking
  the highest preview score, breaking ties in row-major order, without manual
  wind or ads. Across 20 seeds (`42 + 103 × i`, `i = 0…19`), this strategy
  won **199/200**: 20/20 on stages 1–9, 19/20 on stage 10. This is evidence of
  solvability, not a player win rate or a guarantee for every seed.
- Checked all 365 local date strings in 2026 for repeatable states, legal
  openings and target ranges, not for guaranteed wins. The development pass
  compared 1,580 turns with the prior engine on identical inputs: frames,
  boards, scores, counts, wind and refill seeds matched. Stage 1 still gives
  205 points at top left and 1,715 for seed 42, cells 14 → 27 → 26 → wind.
- Reran local headless Chromium checks: seven viewport sizes (320 × 568 to
  1440 × 900), unlock/reload/loop, blocked storage, canceled and completed
  rewards, background countdown pause, daily resume/result/date rollover and
  clipboard success/fallback. No page errors or external requests.

**Next steps:** playtest late-stage difficulty on phones; check frame pacing,
background/resume and clipboard permissions on real iOS/Android hardware.
Only for an authorized WeChat port, replace the mock transport with
`wx.createRewardedVideoAd` and the copy UI with `wx.shareAppMessage` as
described in `minigame/README.md`. Real platform behavior remains untested.

**Constraints and pitfalls:** keep the prototype offline. Never use the mock
timer as proof of real completion. `beginReward` returns a one-shot callback:
pass the live state object, not a captured old board or a reconstructed copy.
Create a fresh callback after cancellation. Do not count `COMBO ×N` as chain
length or double `state.score` in place. Daily limits rely on local time and
storage, not a server; blocked storage retains progress only for this page.

---

## 风铃合鸣 — Mobile frame pacing — December 30, 2026

**Goal:** reduce the small stutters su noticed on a phone. Only the rendering
and feedback code in `minigame/index.html` changed. The embedded `window.BellGame`
source matches the pre-optimization copy byte for byte.

**Bottlenecks and changes**

- Rotating a group inside the branch SVG triggered layout even at idle. Moving
  the swing to the outer SVG, staggering fewer breathing bells and reducing
  glints and petals cut running idle animations from 83 to 31. In a separate
  two-second idle sample at 4× CPU slowdown, layout passes fell from 90 to 0.
- The Chromium trace showed waits for compositor commits during play. Isolate
  board and HUD layout, promote only the shell and board during turns, replace
  per-bell drop shadows and large blurs with gradients, and use one preview
  veil instead of fading dozens of tiles. The score bar now scales rather
  than changing width. Measure the collection flight before writing its DOM.
- Bursts previously created and removed up to 36 nodes per large merge or 49
  per gust, not per display frame. Reuse 42 tile/SVG trees and a pool of 28
  sparks. At normal speed, observed DOM additions during the replay fell from
  493 to 118 and median layout passes from 381 to 99.
- There was no continuous JS game loop: the old rAF counter ran only at victory,
  and the hint and mock ad timers were not hot paths. A turn-only rAF sampler
  now selects lighter effects for the page after 4 of 12 intervals exceed 25 ms.
  Keep the merge, spring, shake, combo and shockwave; limit sparks to 14 and
  reduce ambient motion, wind streaks, shadows and the quietest audio partial.
  System reduced motion still takes precedence. See `minigame/README.md`.

**Measurements:** Headless Chromium 133, software rendering (`--disable-gpu`),
390 × 844 mobile viewport, DPR 2, sound on. Seed 42, warm up for 1.2 s, click
zero-based row-major cells 14 → 27 → 26 → manual wind, waiting for `aria-busy`
to clear after each action. All replays ended at 1,715 points. Medians of three
alternating before/after runs per CPU setting, measured across the four turns:

| CPU slowdown | rAF fps | p95 interval (ms) | Intervals >25 ms | Long tasks (≥50 ms) |
| --- | ---: | ---: | ---: | ---: |
| 1× | 28.4 → 58.8 | 166.6 → 16.8 | 20.2% → 1.2% | 43 → 1 |
| 4× | 11.2 → 44.5 | 283.4 → 50.0 | 87.7% → 15.8% | 101 → 21 |

**Verification:** `node minigame/test.mjs` passed **13/13**. Local Chromium
checks passed at seven sizes (320 × 568 to 1440 × 900), with no page errors or
external requests. Checked touch, mouse, keyboard, previews, hints, 205-point
opening chain, wind, pause mid-burst, mute, adaptive and reduced motion, win,
advance, loss, canceled and completed mock ad, one-time +5 moves and restart.
Checked tile identity and SVG levels against engine results and that no feedback
animations lingered. Headless rAF measures callback pacing, not presented phone
frames. The throttled run still misses 60 fps; retest on real iOS/Android hardware.

---

## 风铃合鸣 — Animation and feedback pass — December 30, 2026

**Goal:** make taps, merges and chains feel responsive while keeping the game
playable offline. Open `minigame/index.html` directly. The opening goal card
becomes a live order on Start, the first valid merge or a manual wind turn.
Try the upper-left bell for a five-bell merge followed by a chain worth 205
points in total. Leave the board idle for 4.5 seconds to see a group hint.

- `minigame/index.html` adds original SVG hanging wind chimes, a brighter
  landscape, glossy tiles, breathing bells, group previews and invalid-tap
  feedback. Merges gather at the selected cell, spring outward and land with
  directional squash and stretch. Chains build in pitch, banner size and shake;
  large groups add a chord and shockwave. Audio is synthesized locally.
- The order tracks individual bells and three score milestones. Four or fewer
  moves trigger a warning. Win and loss screens add a star sequence and score
  count-up or a hint based on the unmet goal. Reduced motion skips the effects.
- The embedded `window.BellGame` engine is unchanged. `minigame/test.mjs` now
  also replays the five frame kinds and checks intermediate boards, totals and
  order counts. `minigame/README.md` describes the feedback and controls.

**Verification:** `node minigame/test.mjs` passed **13/13**. Headless Chromium
133 loaded the local file without page errors or external requests. Checked
seven viewport sizes (320 × 568 through 1440 × 900), captured screenshots,
and exercised touch, mouse, keyboard, hints, preview cancellation, input lock,
pause during a turn, wind, mute persistence, reduced motion, winning, advancing,
losing, canceling the mock video, revival and restart. Device frame pacing and
audible balance still need real iOS/Android checks. No live ad SDK is included.

---

## 风铃合鸣 — December 30, 2026

**Goal:** a playable, offline, portrait-first prototype for a WeChat Mini Game.
Open `minigame/index.html` directly in a modern browser. Merge connected bells
on a 6-column, 7-row board to fill a production order and reach its score
target. A move limit leaves time to plan the landing cell and changing gravity.

### Files and behavior

- `minigame/index.html` contains the UI, CSS, inline SVG, synthesized Web Audio
  and deterministic `window.BellGame` engine. Gravity turns down → right → up →
  left every four valid player merges. Each of two manual turns clears a
  low-level bell per lane so even a full board shifts and can trigger chains.
- `minigame/test.mjs` exercises the embedded engine using only Node built-ins.
  `minigame/README.md` documents play, scoring, the test command, the engine
  boundary and the WeChat port. Existing tools, tests and workflows are unchanged.

### Verification

- Node 24.22.1: `node minigame/test.mjs` — **12/12 passed**, including groups,
  upgrades, all four gravity directions, chains, turn rotation, orders and revival.
- Headless Chromium opened the local file without external requests. Checked
  seven viewport sizes from 320 × 568 to 1440 × 900, mouse, keyboard and
  emulated touch, preview/cancel, pause/restart, score and mute persistence,
  wind changes, winning, advancing, losing and the one-time simulated reward.

### Next steps for WeChat

Export the engine as a module, draw its animation frames on a high-DPI Canvas,
map touch coordinates inside the safe area and adapt audio, storage and app
lifecycle events. Replace `mockRewardedVideo()` with a real rewarded video unit;
grant five moves only on confirmed completion for the same failed round. Test
interrupted ads, backgrounding and frame rates on iOS and Android devices.
The web build has no live ad integration or device certification.

---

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
