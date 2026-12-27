# IronLog

IronLog keeps your workout history in a local JSON file. It needs Python 3.10+
and the standard library. Run `python3 -m ironlog --help` from the repository
root. No account, server or network connection is needed.

```sh
python3 -m ironlog add Squat --sets 8x60,8x60,6x65 --rpe 8.5
python3 -m ironlog history Squat
python3 -m ironlog stats --weeks 6
```

These commands use `./ironlog.json`. Use `--db PATH` to choose another file
and `--json` for machine-readable output. Both options work before or after
the command. A missing database reads as an empty log; the first write creates
it. Its parent directory must exist.

## Reproducible demo

Run this Bash block from the repository root. It uses fixed dates and a new
temporary directory, compares the restored log with the original, then removes
only the demo files. It does not use your default log.

```bash
(
  set -eu
  export PYTHONDONTWRITEBYTECODE=1
  demo=$(mktemp -d ./ironlog-demo.XXXXXX)
  cleanup() {
    for name in log.json sessions.csv restored.json; do
      if [ -f "$demo/$name" ]; then unlink "$demo/$name"; fi
    done
    rmdir "$demo"
  }
  trap cleanup EXIT
  log() { python3 -m ironlog --db "$demo/log.json" "$@"; }

  log add 'Bench press' --date 2026-12-07 --sets 8x60,8x60,6x65 --rpe 8.5 --note 'Paused reps'
  log add 'Bench press' --date 2026-12-14 --sets 5x75,8x65
  log add Squat --date 2026-12-15 --sets 5x200 --unit lb
  log show 1
  log history 'Bench press'
  log pr --exercise 'Bench press'
  log stats --as-of 2026-12-15 --weeks 3
  log export-csv "$demo/sessions.csv"
  python3 -m ironlog --db "$demo/restored.json" import-csv "$demo/sessions.csv"
  cmp "$demo/log.json" "$demo/restored.json"
)
```

Expected stdout (`cmp` is silent when the files match):

```text
added session 1
added session 2
added session 3
Session 1: 2026-12-07  Bench press
Sets: 8x60,8x60,6x65 kg
Volume: 1350.00 kg  Best e1RM: 78.00 kg
RPE: 8.5
Note: Paused reps
Sessions (kg)
ID  DATE        EXERCISE     SETS            RPE  VOLUME   BEST_E1RM
1   2026-12-07  Bench press  8x60,8x60,6x65  8.5  1350.00  78.00
2   2026-12-14  Bench press  5x75,8x65       -    895.00   87.50
Personal records (kg)
EXERCISE     RECORD          VALUE   SET   DATE        ID
Bench press  max_weight      75.00   5x75  2026-12-14  2
Bench press  best_e1rm       87.50   5x75  2026-12-14  2
Bench press  max_set_volume  520.00  8x65  2026-12-14  2
Through 2026-12-15 (kg)
EXERCISE     SESSIONS  SETS  REPS  VOLUME   BEST_E1RM  LAST_DATE
Bench press  2         5     35    2245.00  87.50      2026-12-14
Squat        1         1     5     453.59   105.84     2026-12-15
Weekly volume (kg, Monday start)
WEEK_START  VOLUME
2026-11-30  0.00
2026-12-07  1350.00
2026-12-14  1348.59
exported 3 sessions
imported 3 sessions
```

## Log and review

Each command below follows `python3 -m ironlog [--db PATH]`. Brackets denote
optional arguments.

```text
add EXERCISE --sets REPSxWEIGHT,... [--date YYYY-MM-DD] [--unit kg|lb] [--rpe RPE] [--note TEXT]
list [--exercise NAME] [--since YYYY-MM-DD] [--until YYYY-MM-DD] [--limit N | --all]
show ID
delete ID
history EXERCISE [--since YYYY-MM-DD] [--until YYYY-MM-DD]
pr [--exercise NAME]
stats [--exercise NAME] [--as-of YYYY-MM-DD] [--weeks N]
```

- One session logs **one exercise**. Log different lifts separately, even on the
  same day. `add` defaults to the local date. Quote names with spaces. `add`
  and `history` also accept `--exercise NAME` instead of a positional name.
- Sets are comma-separated, in performance order. Reps must be positive whole
  numbers and weights positive plain decimals. All sets in an entry use one
  unit. Optional RPE is a session rating from 1 to 10 inclusive; fractions are OK.
- `list` shows the 10 most recent matches, ordered by date then ID, newest
  first. Filters include both endpoints. Exercise matching and grouping use
  the complete name, ignoring case and outer whitespace. `history` shows all
  matches oldest first, with each session's sets, volume and best estimate.
- Use the numeric ID from `add` or `list` to `show` the note or `delete` the
  session permanently. New entries don't reuse deleted IDs in that database.

## Weights and reports

Input and display default to kg. `add --unit lb` converts once using exactly
`1 lb = 0.45359237 kg`. JSON stores set weights as decimal strings in kg, not
binary floats or original-unit labels. `list`, `show`, `history`, `pr` and
`stats` accept `--unit lb` for display without changing storage. Kg set strings
keep their full precision. Pound displays and summary measurements round half
up to two decimals **after** calculation. JSON report measurements are strings.

- Set volume is `reps × weight`; session volume sums every set. Volume is
  shown in the selected weight unit multiplied by repetitions.
- Epley's estimated one-rep max (e1RM) is `weight × (30 + reps) / 30` for
  every set, including singles. It is an estimate, not a tested maximum.
- `pr` finds the heaviest set, highest e1RM and largest **single-set** volume
  independently for each exercise. Each result identifies the set, date and
  session. Ties favor the earliest date, then lowest ID, then first set.
- `stats` counts all sessions, sets, reps and volume through `--as-of` (local
  today by default), plus best e1RM and last session date. `--weeks N` only
  changes the weekly section. It includes the current Monday-starting week
  through the cutoff and the preceding N−1 weeks, including zero-volume weeks.
  Default: four weeks. The exercise filter applies to both sections.

## CSV and samples

```sh
python3 -m ironlog export-csv sessions.csv
python3 -m ironlog --db restored.json import-csv sessions.csv
python3 -m ironlog sample example.json
python3 -m ironlog --db example.json stats --as-of 2026-12-27
```

`export-csv` and `import-csv` also have the short names `export` and `import`.
CSV is UTF-8, one session per row. Quote fields that contain commas, quotes or
line breaks. An export always uses exact kg weights. Example import:

```csv
id,date,exercise,sets,unit,rpe,note
,2026-12-07,Bench press,"8x60,8x60,6x65",kg,8.5,Paused reps
,2026-12-15,Squat,5x200,lb,,
```

Only `date`, `exercise` and `sets` are required. Headers can be reordered but
not repeated or unknown. Blank or omitted `unit` defaults to kg. Omit `id` or
leave it blank for automatic numbering in row order. Explicit positive IDs are
preserved and must be unique across both the file and the destination. Import
appends; it validates the entire batch before one atomic save. To merge two logs
with colliding IDs, remove the `id` column from a copy of the incoming CSV.
Rows without IDs are not deduplicated. CSV does not preserve the unused ID
counter after deletions; back up the JSON file for a complete snapshot.

`sample [PATH]` (alias `demo`) writes five fixed December 2026 sessions. A path
overrides `--db`; without either it targets `./ironlog.json`. Both `sample`
and `export-csv` require `--force` to replace an existing destination. **Forced
sample generation replaces the entire valid log**, not just its sample rows.
CSV export cannot target its source database.

## Safety and exit codes

Files are plaintext. Keep backups and use one writer at a time. Saves use a
same-directory temporary file, flush and `fsync`, then atomic replacement.
Database files and output destinations cannot be symlinks. Invalid UTF-8,
broken JSON, unsupported versions or invalid records stop the command, even
`sample --force`. Inspect the file or restore a backup; there is no automatic
repair. Exit codes: `0` success, `1` file, database, import or missing-ID error,
`2` invalid command syntax or argument values.
