# StreakLine

StreakLine keeps habits and check-ins in a local plaintext JSON file. There is
no account, habit limit, subscription, network access or background service.
Run it from the repository root with Python 3.10+ and the standard library.

```sh
python3 -m streakline add Walk --schedule weekdays --notes 'After lunch'
python3 -m streakline add 'Read chapters' --target-per-week 5
python3 -m streakline today
python3 -m streakline check Walk
python3 -m streakline check 'Read chapters' --count 2 --note 'On the train'
python3 -m streakline stats
```

These examples assume a new `./streakline.json`. `--db PATH` selects another
file, `--today YYYY-MM-DD` overrides the local date and `--json` switches to
machine-readable output. These flags work before or after the command. Reading
a missing file shows an empty tracker. The first write creates the file; its
parent directory must exist. Run `python3 -m streakline --help` or add `--help`
to any command.

## Reproducible demo

Run this Bash block from the repository root. It uses a temporary directory,
a fixed date and the built-in sample. Walk has a five-day streak despite a
skip and a weekend. Checking it today makes six. The demo also restores the
export into a fresh database and compares **both** JSON and CSV byte for byte.

```bash
(
  set -eu
  export PYTHONDONTWRITEBYTECODE=1
  demo=$(mktemp -d ./streakline/demo.XXXXXX)
  cleanup() {
    for name in habits.json habits.csv copy.json copy.csv; do
      if [ -f "$demo/$name" ]; then unlink "$demo/$name"; fi
    done
    rmdir "$demo"
  }
  trap cleanup EXIT
  track() { python3 -m streakline --db "$demo/habits.json" --today 2026-12-29 "$@"; }

  track sample
  track today
  track check Walk
  track add French --schedule mon,tue,thu --started 2026-12-28
  track skip French 2026-12-28 --note Travel
  track check French --count 2 --note Dialogues
  track history French
  track stats
  track heatmap Walk --weeks 2
  track export "$demo/habits.csv"
  python3 -m streakline --db "$demo/copy.json" import "$demo/habits.csv"
  python3 -m streakline --db "$demo/copy.json" export "$demo/copy.csv"
  cmp "$demo/habits.json" "$demo/copy.json"
  cmp "$demo/habits.csv" "$demo/copy.csv"
)
```

Expected stdout (both `cmp` commands are silent on success):

```text
sampled 4 habits
Today: 2026-12-29
Due (2)
  1  Walk
  2  Read chapters  2/3 this week
Done (1)
  3  Stretch
Skipped (0)
Missed (1)
  3  Stretch  2026-12-28
checked habit 1
added habit 5
skipped habit 5
checked habit 5
DATE        ID  NAME    COUNT  NOTE
2026-12-29  5   French  2      Dialogues
2026-12-28  5   French  skip   Travel
Through 2026-12-29
ID  NAME           SCHEDULE     STATUS  UNIT   CURRENT  BEST  7D             30D            90D            ALL
1   Walk           weekdays     active  days   6        6     100.00% (4/4)  100.00% (6/6)  100.00% (6/6)  100.00% (6/6)
2   Read chapters  3/week       active  weeks  1        1     100.00% (1/1)  100.00% (1/1)  100.00% (1/1)  100.00% (1/1)
3   Stretch        daily        active  days   1        1     66.67% (2/3)   66.67% (2/3)   66.67% (2/3)   66.67% (2/3)
5   French         mon,tue,thu  active  days   1        1     100.00% (1/1)  100.00% (1/1)  100.00% (1/1)  100.00% (1/1)
Walk through 2026-12-29
Monday      M T W T F S S
2026-12-21  # # s # # - -
2026-12-28  # #
# checked  s skipped  x missed  ? due  - no daily goal
exported 5 habits
imported 5 habits
exported 5 habits
```

## Manage habits

Each command follows `python3 -m streakline [--db PATH]`. Brackets indicate
optional arguments. `HABIT` is a positive ID or a quoted exact name, ignoring
case and outer whitespace. Digits alone select an ID, so use the ID for a
numeric name. Names must be nonempty, printable, single-line and unique even
among archived habits. All dates are strict `YYYY-MM-DD` calendar dates.

```text
add NAME [--schedule DAYS | --target-per-week N] [--started DATE] [--notes TEXT]
list [--all]
show HABIT
rename HABIT NAME
edit HABIT [--name NAME] [--schedule DAYS | --target-per-week N] [--started DATE] [--notes TEXT]
archive HABIT
unarchive HABIT
delete HABIT --yes
```

- `add` defaults to `daily`, starting today. `DAYS` accepts `daily`, `weekdays`
  (Mon–Fri), `weekends` (Sat–Sun) or a comma-separated list of distinct
  `mon,tue,wed,thu,fri,sat,sun` abbreviations. Case and surrounding spaces
  don't matter. Lists are stored in week order, using a preset if equivalent.
- `--target-per-week N` sets a positive integer goal **instead** of scheduled
  days. It counts units, not distinct dates. Ten chapters a week is valid.
- `edit` changes only supplied fields. `--notes ''` clears notes. Switching
  schedules or goal types rescores the full history; it does not erase entries.
  A future start is allowed, but you cannot move the start past an entry.
- `archive` hides a habit from `today` and default `list` and `stats` reports.
  Use `--all` to include archived habits in those lists. Archiving is not a
  pause: scoring still uses the recorded schedule. Unarchive to change history.
- `delete` requires `--yes` (or `--force`) and permanently removes the entire
  habit and history. `add` does not reuse deleted IDs.

## Record a day

```text
check HABIT [DATE] [--count N] [--note TEXT]
skip HABIT [DATE] [--note TEXT]
uncheck HABIT [DATE]
history [HABIT]
```

The date defaults to today. Backfill a check or skip on any date from the
habit's start through today. A check has a positive integer count (default 1).
A skip is excused, with count 0. There is one entry per habit per day. To
correct a date, count or note, first `uncheck` the old entry (including a skip),
then record the replacement. A second check never silently replaces a note.
`history` lists checks and skips through today, newest first, including archived
habits. Use `show` to inspect one habit's full stored history, even when using
an earlier `--today` for the scores.

## Reminders and scoring

```text
today
stats [HABIT] [--all]
heatmap HABIT [--weeks N]
```

Run `today` when you open a terminal, or schedule that read-only command with
your local scheduler using the repository as the working directory and an
absolute `--db` path. StreakLine itself does not send notifications.

- **Due** shows active habits still due today, including weekly progress below
  target. **Done** includes today's checks on day-based habits and any weekly
  goal already met this week. **Skipped** shows today's excuses for goals not
  already met. Future starts and unlogged off-days are not due.
- **Missed** independently checks the most recent scheduled date *before*
  today, or the previous ISO week (dated Sunday). It lists only actual misses,
  not older gaps. A habit can be done today and still show yesterday's miss.
- **Scheduled days:** each checked scheduled day earns one streak day regardless
  of count. Off-days and skips neither add to nor break the streak. Bonus checks
  on off-days remain visible. A missed scheduled day resets the current streak
  only after that day ends. The longest streak retains the best run.
- **Weekly goals:** counts sum Monday through Sunday, including across New Year.
  The first week uses the full goal starting on `started`. Reaching the target
  awards one streak week immediately; excess doesn't carry forward. An open
  week below target is pending, even on Sunday. Skipping silences today's
  reminder. At week close, a short week with a skip is excused, not earned;
  otherwise a short week breaks the streak. Reaching the goal wins over skips.
- **Completion:** `stats` shows completed/scored opportunities and percentages
  for the last 7, 30 and 90 calendar days (including today), and all time through
  today. Only completed or missed scheduled days/weeks count. Skips, pending
  periods and dates before the start are excluded. Weeks are assigned to their
  Sunday, or today for an already successful open week. No scored opportunities
  displays `-` (`null` in JSON), not 0%. A named `stats` includes that habit
  even if archived. `--today` changes the cutoff, not the stored settings.
- **Calendar:** `heatmap` (alias `calendar`) shows the last N Monday-first
  weeks including this one (default 8). `#` checked, `s` skipped, `x` missed,
  `?` due today, `-` no daily requirement. Blanks precede the start or follow
  today. Weekly rows also show count, target and status.

`--json` works on every command. Reports include `as_of`. `list` and `stats`
return `habits`; `show` returns `habit` with `checkins`. Each summary has
`current_streak`, `longest_streak` and `streak_unit`. `stats` and `show` add
`completion` with `7d`, `30d`, `90d`, `all`, each containing `completed`,
`opportunities` and `rate_pct`. `today` returns `due`, `done`, `skipped` and
`missed` arrays. `history` returns `history`, and `heatmap` returns `weeks`.

## CSV and samples

```sh
python3 -m streakline export habits.csv
python3 -m streakline --db restored.json import habits.csv
python3 -m streakline sample example.json
python3 -m streakline --db example.json --today 2026-12-29 today
```

`export` and `import` also accept `export-csv` and `import-csv`. The UTF-8 CSV
is flat: no embedded JSON. Here is a complete example:

```csv
type,id,name,started,schedule,target_per_week,notes,archived,date,count,note
habit,1,Walk,2026-12-21,"mon,wed,fri",,After lunch,false,,,
check,1,,,,,,,2026-12-21,1,Park
skip,1,,,,,,,2026-12-23,0,Travel
habit,2,Read chapters,2026-12-21,,3,,false,,,
check,2,,,,,,,2026-12-22,2,"Chapters 1, 2"
```

- Supply every header exactly once, in any order. Every row needs the full
  column count. Leave unused cells empty; use CSV quoting for commas, double
  quotes and line breaks. The importer also accepts a UTF-8 BOM.
- `habit` supplies a positive `id`, `name`, `started`, exactly one of `schedule`
  or `target_per_week`, optional `notes` and `archived` (`true` or `false`).
- `check` and `skip` refer to a **preceding habit row in this CSV** by `id`.
  Supply `date` on or after `started`, `count` (positive for checks, `0` for
  skips) and optional `note`. Duplicate habit/date pairs are invalid. Imports
  preserve all dates regardless of the reporting cutoff.
- A single optional `next_id` row uses only `type` and `id`. Its value must
  exceed every imported habit ID. Export includes it when deleting high IDs
  left a counter gap. Import retains the larger of the two counters.
- **Append only:** duplicate IDs or case-insensitive names within the CSV or
  against the destination reject the **entire** import, without saving any rows.
  There is no automatic merge or renumbering. To resolve a conflict, change the
  name or ID and update related check/skip IDs before retrying. To restore a
  snapshot, import it into a new file. Exports include archived habits, sorted
  by ID, then entries by ascending date. Re-exporting a fresh restore produces
  identical CSV bytes. Export requires `--force` to replace an existing file
  and cannot overwrite its own database.
- `sample [PATH] [--force]` creates four fixed habits for December 29, 2026.
  `PATH` overrides `--db`. A missing or valid empty database is allowed.
  `--force` replaces a valid nonempty database, **never a corrupt one**.

## Safety and exit codes

Keep backups, protect plaintext notes and use one writer at a time. StreakLine
validates version 1 JSON before acting, including record shapes, types, dates,
unique keys, names, IDs, check-ins and the next-ID counter. Invalid databases
stop the command. Database and output paths cannot be symlinks. Saves and
exports flush and `fsync` a temporary file beside the destination before atomic
replacement. Exit codes: `0` success, `1` data or file error, `2` invalid usage.

Run `python3 -m unittest tests.test_streakline` for the focused suite.
