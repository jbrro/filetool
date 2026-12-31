# LeafLedger

LeafLedger keeps houseplant reminders and a dated care log in one local JSON
file. No accounts, subscriptions, ads or network access. Run it from the
repository root with Python 3.10+ and the standard library. Nothing to install.

Start with an empty collection. Give the plant a name, then use the ID printed
by `add` to set up care. Here, the first watering reminder is seven days from
today. If you know the last watering date, pass it as `--anchor` instead.

```sh
python3 -m leafledger add Pothos --species 'Golden pothos' --location Study
python3 -m leafledger plan 1 water --interval 7
python3 -m leafledger plan 1 custom --label 'Wipe leaves' --interval 14
python3 -m leafledger agenda --days 15
python3 -m leafledger due
```

The default file is `./leafledger.json`. Use `--db PATH` to choose another,
`--today YYYY-MM-DD` to override the local date and `--json` for machine-readable
output. All three work **before or after** any command. Reading a missing file
shows an empty collection. The first write creates the file; its parent directory
must exist. Run `python3 -m leafledger --help` or add `--help` to a command.

## Reproducible demo

Run this Bash block from the repository root. It uses a temporary collection
and a fixed date. The fern is two days overdue; the pothos is due today. Log
the watering, defer the other reminder, then compare both files after a CSV
round trip. The block cleans up its own files.

```bash
(
  set -eu
  export PYTHONDONTWRITEBYTECODE=1
  demo=$(mktemp -d ./leafledger/demo.XXXXXX)
  cleanup() {
    rm -f "$demo/plants.json" "$demo/plants.csv" "$demo/copy.json" "$demo/copy.csv"
    rmdir "$demo"
  }
  trap cleanup EXIT
  care() { python3 -m leafledger --db "$demo/plants.json" --today 2026-12-31 "$@"; }

  care sample
  care list
  care due
  care stats
  care done 1 water --amount 150ml --note 'Soil was dry'
  care snooze 2 water --until 2027-01-02
  care agenda --days 7
  care history --plant 1
  care export "$demo/plants.csv"
  care import "$demo/plants.csv" --db "$demo/copy.json"
  care export "$demo/copy.csv" --db "$demo/copy.json"
  cmp "$demo/plants.json" "$demo/copy.json"
  cmp "$demo/plants.csv" "$demo/copy.csv"
)
```

Expected stdout (both `cmp` checks are silent on success):

```text
sampled 3 plants
ID  PLANT   LOCATION  STATUS  NEXT DUE    TASK
1   Fern    Bathroom  active  2026-12-29  water
2   Pothos  Study     active  2026-12-31  water
3   Aloe    Kitchen   active  2027-01-07  water
DUE         OVERDUE  ID  PLANT   LOCATION  TASK
2026-12-29  2d       1   Fern    Bathroom  water
2026-12-31  0d       2   Pothos  Study     water
As of 2026-12-31
ID  PLANT   DONE  ON TIME        OVERDUE  MOST NEGLECTED
1   Fern    1     100.00% (1/1)  1        Fern: water (2d)
2   Pothos  1     0.00% (0/1)    0        -
3   Aloe    1     100.00% (1/1)  0        -
-   Total   3     66.67% (2/3)   1        Fern: water (2d)
done water for plant 1 on 2026-12-31; next due 2027-01-04
plant 2: water every 7d; due 2027-01-02
DUE         IN  ID  PLANT   LOCATION  TASK
2027-01-02  2d  2   Pothos  Study     water
2027-01-03  3d  2   Pothos  Study     rotate
2027-01-04  4d  1   Fern    Bathroom  water
2027-01-04  4d  2   Pothos  Study     custom:Wipe leaves
DATE        ID  PLANT  TASK   DUE         RESULT   AMOUNT  NOTE
2026-12-31  1   Fern   water  2026-12-29  late     150ml   Soil was dry
2026-12-25  1   Fern   water  2026-12-26  on time  150ml
exported 3 plants
imported 3 plants
exported 3 plants
```

## Manage plants

Each command follows `python3 -m leafledger`. Brackets mark optional arguments.
`ID` always means the positive integer **plant ID**. All dates use `YYYY-MM-DD`.

```text
add NAME [--species TEXT] [--location TEXT] [--notes TEXT] [--acquired DATE]
edit ID [--name NAME] [--species TEXT] [--location TEXT] [--notes TEXT] [--acquired DATE]
archive ID
unarchive ID
remove ID --yes
```

- Active names must be unique, ignoring case and surrounding whitespace.
  `edit` changes only supplied fields. Use `''` to clear an optional field,
  for example `edit 1 --acquired ''`. Notes can contain tabs and line breaks.
- Archiving hides a plant from `list`, `due`, `agenda` and `stats` without
  moving its dates. Use `--all` on these commands to include archived plants.
  `show` and `history` still work. If another plant has taken the name, rename
  one before unarchiving. Reminders can already be overdue when restored.
- `remove ID --yes` permanently deletes the plant, all its plans and its
  entire log. Deleting a plant does not recycle its ID.

## Schedule and record care

```text
plan ID TASK [--label TEXT] --interval DAYS [--anchor DATE] [--disabled]
edit-plan ID TASK [--label TEXT] [--interval DAYS] [--enable | --disable]
snooze ID TASK [--label TEXT] (--until DATE | --clear)
done ID TASK [--label TEXT] [--date DATE] [--amount TEXT] [--note TEXT]
remove-plan ID TASK [--label TEXT] --yes
```

`TASK` is `water`, `fertilize`, `mist`, `prune`, `repot`, `rotate` or `custom`.
Only `custom` takes a label, which is required every time you address that
plan: `done 1 custom --label 'Wipe leaves'`. Each plant can have one plan per
built-in task and one per distinct custom label, ignoring case. Disabled plans
still occupy their slots.

- `--interval` is a whole number of days, at least 1. The initial anchor is
  the supplied start or last-done date, default today. It is **not** a log
  entry. The first due date is the anchor **plus** the interval. An interval
  edit recalculates from the current anchor, not the day you make the edit.
- `snooze` sets a date no earlier than today. The reminder is due on the later
  of `anchor + interval` and `snooze_until`. A snooze never moves the anchor
  or brings a task forward. A missed snooze becomes overdue; `--clear`
  removes the deferral. Disabling a plan hides reminders without resetting it.
- `done` records today's date by default. Backdate with `--date`, but not
  before the initial anchor or the most recent completion of this plan. Same-day
  entries are allowed. Future completions, disabled plans and archived plants
  are rejected. `--amount` is a single line of text like `250ml`; `--note`
  can be multiline. The next reminder starts from the actual completion date
  and any snooze clears. Dates must fit the calendar through `9999-12-31`.
- `remove-plan ... --yes` removes the schedule, **not** its history. Old
  entries remain in stats and are marked `retired` in the data. Creating the
  same task again starts a new schedule independent of those entries.

## Read reminders and reports

```text
list [--all]
show ID [--limit N]
due [--all]
agenda [--days N] [--all]
history [--plant ID] [--task TASK] [--label TEXT] [--from DATE] [--to DATE]
stats [--all]
```

- `list` shows each plant by ID and the first enabled reminder, or `-` for
  none. `show` includes all plans, even disabled ones, and the latest five
  entries by default. `--limit` must be positive.
- `due` shows overdue tasks first, then tasks due today (`0d`). `agenda`
  excludes overdue tasks and shows the next N calendar days **including
  today** (default 7, minimum 1). Each plan appears at most once; LeafLedger
  does not assume you'll complete it on schedule. Ties sort by plant ID,
  then task and case-folded label.
- `history` (alias `log`) includes archived plants and removed plans. Filters
  combine, both date bounds are inclusive, and `--label` implies `custom`.
  Entries sort by completion date, newest first, with the most recently
  recorded first on ties. The log uses the plant's current name.
- `stats` counts completions through today, including past care for disabled
  or removed plans. An entry is on time if completed **on or before the due
  date saved at completion**, including any snooze. Later edits never change
  that comparison. Rates use all completions, not an average of plant rates.
  No completions gives `-` (`null` in JSON). Overdue counts only enabled plans
  due **before** today. The most neglected task is the first of those in `due`
  order, per plant and overall; no overdue task gives `-`.

`--today` affects date comparisons and defaults, not historical reconstruction.
Plans always reflect the current file. `history` and `show` can still display
later entries when you move `--today` back. `--json` works on every command.
Read results include `as_of`: `list` returns `plants` with `next_due`; `show`
returns `plant`, `plans` and `history`; `due` and `agenda` return `tasks` with
`days_overdue` and `days_until` respectively. `history` returns `history`.
`stats` returns `plants` and `total` with `completions`, `on_time`,
`on_time_pct`, `overdue` and `most_neglected` (a task or `null`).

## Sample and CSV

```text
sample [PATH] [--force]
export PATH [--force]
import PATH
```

`sample` creates three plants, six plans and three completions relative to
today. A positional path overrides `--db`. Replacing a non-empty database
requires `--force`; even then, a corrupt file is never replaced. `export`
and `import` also accept `export-csv` and `import-csv`.

CSV is UTF-8 (optional BOM on input). The header is:

```csv
type,id,name,species,location,notes,acquired,archived,plant_id,task,interval,start,anchor,label,enabled,snooze_until,date,due,amount,note,retired
```

Supply every header exactly once, in any order. Use full-width rows, leave
unused cells empty and use CSV quoting for commas, quotes and newlines.
Booleans are lowercase `true` or `false`. IDs and intervals are positive
integers. Leave optional dates empty when absent.

| `type` | Columns used besides `type` |
|---|---|
| `plant` | `id`, `name`, `species`, `location`, `notes`, `acquired`, `archived` |
| `plan` | `plant_id`, `task`, `interval`, `start`, `anchor`, `label`, `enabled`, `snooze_until` |
| `log` | `plant_id`, `task`, `label`, `date`, `due`, `amount`, `note`, `retired` |
| `next_id` | `id` only; optional once, greater than every imported plant ID |

Use a self-contained batch: plants first, then plans and log entries in
recorded order. Logs for a current plan must match its task and exact label,
run forward from `start` and end at `anchor`. Without completions, `anchor`
equals `start`. A retired log still needs its plant, but not a current plan.
An expired snooze is a valid saved date. To restore future-dated test data,
set `--today` at least as late as the last completion.

Import appends without renumbering and keeps the larger next-ID counter.
It validates the incoming records and the combined collection before writing.
A bad row, duplicate ID or conflicting active name rejects the **whole batch**.
Export includes archived plants, disabled plans, the full log and the counter
so a fresh-file restore preserves even gaps after deletions. Replacing an
export requires `--force`; export cannot target its own database.

## Data file and limitations

The database is UTF-8 JSON. An empty version 1 snapshot looks like this:

```json
{"version": 1, "next_id": 1, "plants": [], "plans": [], "log": []}
```

Each array holds objects with exactly the fields of its corresponding CSV row,
without `type`. Use JSON integers and booleans, strings for text and ISO dates,
and `null` for absent `acquired` or `snooze_until`. Plan due dates are calculated;
log `due` values are historical snapshots. Unknown versions, duplicate keys,
bad types, broken references or inconsistent schedules stop the command.

- **Single writer, plaintext.** Keep backups. No encryption, locking, syncing
  or background notifications. Run `due` to check reminders. Database and
  export files cannot be symlinks. Writes flush and `fsync` a temporary file
  in the destination directory before atomic replacement.
- Exit codes: `0` success (including empty reports), `1` data, file or business
  error, `2` invalid command syntax. Run the focused suite with
  `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests.test_leafledger`.
