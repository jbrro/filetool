# PawLedger

PawLedger keeps a household's pet-care records in one local JSON file. Check
`agenda` before giving a dose, then record who gave it and when. `history`
answers questions like “When did we last apply the flea preventive?” The
same file holds supply levels, recurring chores, vet visits and weights.
No accounts, network connection or third-party packages are needed.

## Run it

Run `python3 -m pawledger` from the repository root with Python 3.10 or newer.
There's nothing to install. For example, to start a new household:

```sh
python3 -m pawledger add Pip --species cat --weight 4.25
python3 -m pawledger task Pip 'Clean litter box' --interval 1
python3 -m pawledger agenda
python3 -m pawledger done Pip 'Clean litter box' --who Sam
python3 -m pawledger show Pip --json
```

The default file is `./pawledger.json`. Reading a missing file shows an empty
household. The first write creates it; its parent directory must already exist.
These options work **before or after any command**:

- `--db PATH` selects a different database.
- `--today YYYY-MM-DD` substitutes a fixed date for the local calendar date.
  Use the same date throughout a demo or move forward. Existing logs, birthdates,
  completed visits and medication pause/restart dates cannot be in the future.
- `--json` prints machine-readable results instead of tables or confirmations.

Run `python3 -m pawledger --help` or add `--help` to a command. Dates are
`YYYY-MM-DD`; clock times are local, 24-hour `HH:MM`. Quote names with spaces.

## Reproducible demo

Run this Bash block from the repository root. It uses a clean temporary
directory, not your household file. Check Fig's last preventive, record
Maple's morning dose and see the refill warning. The final two comparisons
verify a lossless restore, then the block cleans up.

```bash
(
  set -eu
  export PYTHONDONTWRITEBYTECODE=1
  demo=$(mktemp -d)
  cleanup() {
    for name in pets.json pets.csv copy.json copy.csv; do
      if [ -f "$demo/$name" ]; then unlink "$demo/$name"; fi
    done
    rmdir "$demo"
  }
  trap cleanup EXIT
  paw() { python3 -m pawledger --db "$demo/pets.json" --today 2027-01-02 "$@"; }

  paw sample
  paw list
  paw history --pet Fig
  paw agenda --days 2
  paw dose Maple 'Joint chew' --time 07:55 --who Jo
  paw done Fig Litter --who Sam
  paw agenda
  paw adherence --days 2
  paw stats
  paw export "$demo/pets.csv"
  paw import "$demo/pets.csv" --db "$demo/copy.json"
  paw export "$demo/copy.csv" --db "$demo/copy.json"
  cmp "$demo/pets.json" "$demo/copy.json"
  cmp "$demo/pets.csv" "$demo/copy.csv"
)
```

Expected stdout (both `cmp` commands are silent on success):

```text
sampled 2 pets
PET    SPECIES  AGE  STATUS  NEXT DOSE                      NEXT TASK          NEXT VISIT
Maple  dog      4y   active  2027-01-02 08:00 Joint chew    2026-12-31 Nails   -
Fig    cat      2y   active  2027-01-02 #1 Flea preventive  2027-01-02 Litter  2027-01-04
DATE        ID  PET  MED / TASK       SLOT  STATUS  TIME  WHO  REASON / NOTE
2026-12-02  6   Fig  Flea preventive  1     given   -     Jo   Applied after brushing
Agenda 2027-01-02 through 2027-01-04
DATE        TIME   PET    TYPE   ITEM                         DETAILS
2026-12-31  -      Maple  task   Nails                        OVERDUE 2d
2027-01-02  08:00  Maple  dose   Joint chew #1 (0.5 tablet)   pending With breakfast
2027-01-02  -      Fig    dose   Flea preventive #1 (1 tube)  pending
2027-01-02  -      Fig    task   Litter                       due today
2027-01-03  08:00  Maple  dose   Joint chew #1 (0.5 tablet)   pending With breakfast
2027-01-04  08:00  Maple  dose   Joint chew #1 (0.5 tablet)   pending With breakfast
2027-01-04  14:30  Fig    visit  Annual exam                  in 2d Oak Vet
dose 14: Maple / Joint chew 2027-01-02 slot 1 given; 1 tablet left
WARNING: Joint chew: low supply; refill needed.
completed Fig / Litter on 2027-01-02
Agenda 2027-01-02 through 2027-01-02
DATE        TIME   PET    TYPE  ITEM                         DETAILS
2026-12-31  -      Maple  task  Nails                        OVERDUE 2d
2027-01-02  08:00  Maple  dose  Joint chew #1 (0.5 tablet)   given Jo 07:55 With breakfast
2027-01-02  -      Fig    dose  Flea preventive #1 (1 tube)  pending
REFILL: Maple / Joint chew - 1 tablet left (low)
Adherence 2027-01-01 through 2027-01-02
PET      MEDICATION       SLOTS  GIVEN  LATE  SKIPPED  MISSED  PENDING  ON TIME  STREAK
Maple    Joint chew       2      2      0     0        0       0        100%     2
Fig      Flea preventive  1      0      0     0        0       1        -        0
Overall  -                3      2      0     0        0       1        100%     1
As of 2027-01-02
Pets: 2  Active meds: 2  Low supply: 1
Doses this week: 2  This month: 2
Overdue tasks: 1  Upcoming visits: 1
exported 2 pets
imported 2 pets
exported 2 pets
```

## Command reference

Prefix each command with `python3 -m pawledger`. Uppercase words are values
you supply; square brackets mark optional arguments. Pet names are unique
even in the archive. Medication and task names are unique within their own
category for each pet. Name matching ignores case. IDs printed by commands
and reports stay the same after a pet is renamed.

### Pets

- `add PET [--weight KG]` creates a pet. A baseline weight becomes today's
  first weight entry. `edit PET [--name NEW_NAME]` changes existing details.
  Both accept `--species`, `--breed`, `--sex`, `--birthdate`, `--microchip`,
  `--vet`, `--phone`, `--allergies` and `--notes`. Use `''` to clear an
  optional field on edit. Age is shown in completed years when known.
- `archive PET` hides the pet from active views; `unarchive PET` restores it.
  Archiving does not pause a medication or delete records.
- `remove PET --yes` **permanently deletes** the pet and all its medications,
  doses, tasks, completions, visits and weights. Export a backup first.

### Medication schedules and stock

```text
med PET MED --dose AMOUNT --unit UNIT [--schedule KIND]
    [--interval N | --weekdays DAYS | --day D] [--start DATE]
    [--end DATE | --course N] [--times-per-day N] [--times HH:MM,...]
    [--instructions TEXT] [--supply AMOUNT] [--threshold AMOUNT]
```

`--dose` is the positive amount **per slot**. The unit can be `tablet`, `ml`,
`mg`, `drops` or a custom label. There is no unit conversion. Use decimal
numbers such as `0.5`, with up to three fractional digits. A schedule is
daily by default. You can omit `--schedule` when the rule specifies the kind.

| Kind | Rule | Eligible dates |
|---|---|---|
| `daily` | No extra flag | Every day |
| `every` | `--interval N` | Start, then every N calendar days from that anchor, across months and years |
| `weekdays` | `--weekdays mon,wed,fri` | Listed days only; use distinct three-letter names from `mon` through `sun` |
| `monthly` | `--day D` | Day 1–31; clamp to the month's last day, then return to D when possible. Day 31 gives Feb 28 or 29, then Mar 31. |
| `as-needed` | No extra flag | Log only; no scheduled doses or adherence denominator |

`--start` defaults to today. `--end` is inclusive; `--course N` counts N
calendar days including the start, not N administrations. Only dates in that
range are eligible. Slots are numbered 1–6, default one. `--times 08:00,20:00`
sets two slots unless a matching `--times-per-day` is supplied. Times must be
distinct and increasing. As-needed medications can have numbered slots for
separate administrations, but not clock times.

- `disable PET MED` pauses reminders and rejects new dose logs, including
  backfills, until `enable PET MED`. Resuming keeps the original anchor and
  course end. Pauses cover the disable date up to, but not including, the
  restart date. Slots logged before disabling that day still count. A same-day
  restart cancels the pause. History is retained.
- `--supply` is stock in the dose unit, not a count of administrations. Omit it
  for untracked stock. `--threshold` (also `--refill-threshold`) defaults to zero
  and requires tracked stock when supplied. `refill PET MED AMOUNT` **adds** a
  positive amount to tracked stock. For example, `--dose 0.5 --unit tablet
  --supply 3 --threshold 1` starts with three tablets, enough for six slots.

### Dose log and duplicate protection

```text
dose PET MED [--slot N] [--date DATE] [--time HH:MM] [--who NAME]
     [--status given|late|skipped] [--reason TEXT] [--note TEXT] [--force]
undo-dose ID
```

The defaults are today and `given`. Specify `--slot` when there is more than
one. `--time` records the actual clock time, not the slot. A `given` dose
after its scheduled time is recorded as `late`; you can also mark it late
explicitly. `skipped` requires `--reason`, consumes no stock and does not
block a later administration. You cannot skip an already given slot.

Backdating is allowed on eligible dates, including within a course that has
since ended. Future dates, off-schedule days, paused days and dates outside
the course are rejected. `--force` does not bypass those checks.

**Check a duplicate warning before acting.** If a given or late dose already
exists for this pet, medication, date and slot, the command exits with code 1
without writing. `--json` also returns a `warnings` array on stdout. Only use
`--force` to document another administration that actually occurred. It keeps
both records and the warning; the agenda flags repeated administrations.

Every administration, including a forced one, reduces tracked stock by the
dose amount, never below zero. At or below the threshold, the command warns
that stock is low or out. `undo-dose ID` deletes one log entry by its ID from
`history` and restores only what it actually deducted. If less than a dose
was left, undo restores that smaller amount.

### Care, appointments and weight

- `task PET TASK (--interval N | --weekdays DAYS) [--start DATE]` uses a
  free-form name such as `Feeding`, `Litter`, `Grooming`, `Nails`, `Bath`,
  `Flea/tick`, `Deworming` or `Wash bedding`. The first due date is the start
  (default today) or the first selected weekday on or after it.
- `done PET TASK [--date DATE] [--who NAME] [--note TEXT]` records care from
  the start through today. The latest completion determines the next date:
  N days later or the next matching weekday strictly after it. An older
  backfill does not move the schedule backward.
- `snooze PET TASK --days N` defers the reminder N days from today or the due
  date, whichever is later. It does not log a completion. A new latest
  completion clears the snooze. Past due dates are flagged `OVERDUE`.
- `visit PET DATE --reason TEXT [--time HH:MM] [--clinic TEXT] [--cost AMOUNT]
  [--notes TEXT] [--follow-up DATE] [--status scheduled|done|cancelled]` logs
  a visit. Past visits default to done; today and future dates default to
  scheduled. Cost is non-negative with up to two decimal places. Follow-ups
  cannot precede the visit.
- `visit-status ID scheduled|done|cancelled [--follow-up DATE]` changes the
  visit shown by `show`. A future visit cannot be done. Cancellation hides
  the appointment and its follow-up. A follow-up remains visible when overdue;
  use `--follow-up ''` to clear it without deleting the visit.
- `weight PET KG [--date DATE] [--note TEXT]` records positive kilograms with
  up to three fractional digits, through today. `weights PET` lists entries
  and shows the latest, minimum, maximum and change since the first reading.
  For 30- and 90-day changes it uses the last reading on or before each
  cutoff, or the earliest available if there is no older reading. Higher
  IDs break ties on the same date.

### Views and adherence

- `list [--all]` (alias `pets`) shows the next pending dose, task and scheduled
  visit per pet. `show PET [--limit N]` includes details, medications, chores,
  visits, weight trend and the latest N dose logs (default 10).
- `meds [PET] [--all]` shows schedules, instructions and supply, including
  disabled and ended courses. `agenda [--days N] [--all]` covers today plus
  the next N days inclusive (default 0, maximum 3660). It shows slot status,
  the next due or overdue reminder for each task, upcoming appointments,
  follow-ups and current refill alerts for active medications.
- `history [--pet PET] [--med MED] [--from DATE] [--to DATE] [--status
  given|late|skipped|done] [--limit N]` shows actual logs, newest date and ID
  first. Bounds are inclusive. `done` selects care completions. `--med` (also
  `--medication`) selects only dose logs, not chores.
- `stats [--all]` counts pets, active medications, actual administrations
  since Monday and since the first of the month, overdue tasks, low or empty
  supplies and upcoming visits. `search QUERY` matches text without regard
  to case across pets, medications, tasks, visits and logs, including notes.
- `adherence [--pet PET] [--med MED] [--from DATE | --days N] [--to DATE]
  [--all]` compares scheduled slots with the log per medication and overall.
  The inclusive window defaults to 30 days ending today; `--to` cannot be in
  the future. The maximum window is 36,600 days. `--medication` also works.

Views with `--all` exclude archived pets by default. `show`, `weights`,
`history` and `search` can always access archived records.

For adherence, **one scheduled slot counts once**. The first administration
by ID takes precedence over skips and later duplicates. `late` is included
in `given`. An unlogged past slot is `missed`; a slot today is `pending`,
even after its clock time. Thus scheduled = given + skipped + missed + pending.
The on-time percentage uses only given slots with both scheduled and actual
times. A late administration isn't on time. No timed data is shown as `-`
(`null` in JSON). The streak counts consecutive fully given **scheduled** days
within the window, ignoring days without slots. A miss or skip breaks it;
today's pending slots neither extend nor break it. Overall requires all
selected medications due that day to be fully given.

## Sample data and CSV

- `sample [PATH] [--force]` creates two pets and example records relative to
  today. The optional path overrides `--db`. Replacing a non-empty household
  requires `--force`. Even with `--force`, an invalid database is never replaced.
- `export PATH [--force]` (alias `export-csv`) writes all records, including
  archives, pause history and the next ID. Replacing an existing export
  requires `--force`; the database itself cannot be an export target.
- `import PATH` (alias `import-csv`) appends a **self-contained** batch without
  renumbering. For a restore, pick a new `--db` path. Both the batch and the
  combined household must validate before anything is written. A malformed
  row, conflicting ID or name, or broken reference rejects the entire batch.
  The larger next-ID counter wins. Use a `--today` no earlier than the logs.

CSV is UTF-8 (a BOM is accepted on input). The header is:

```csv
type,id,name,species,breed,birthdate,sex,microchip,allergies,vet,phone,notes,archived,pet_id,dose_milli,unit,start,schedule,interval,weekdays,day,slots,times,end,instructions,supply_milli,threshold_milli,pauses,medication_id,date,slot,status,time,who,note,reason,debited_milli,forced,snooze_until,task_id,clinic,cost_cents,follow_up,kg
```

Include every column exactly once, in any order. Use full-width rows, leave
unused and null cells empty, and quote commas, quotes and line breaks with
standard CSV quoting. Use lowercase `true` or `false` for booleans. Include
exactly one `next_id` row. The other seven types correspond to JSON records.

| `type` | Columns used besides `type` |
|---|---|
| `pet` | `id`, `name`, `species`, `breed`, `birthdate`, `sex`, `microchip`, `allergies`, `vet`, `phone`, `notes`, `archived` |
| `medication` | `id`, `pet_id`, `name`, `dose_milli`, `unit`, `start`, `schedule`, `interval`, `weekdays`, `day`, `slots`, `times`, `end`, `instructions`, `supply_milli`, `threshold_milli`, `pauses` |
| `dose` | `id`, `pet_id`, `medication_id`, `date`, `slot`, `status`, `time`, `who`, `note`, `reason`, `debited_milli`, `forced` |
| `task` | `id`, `pet_id`, `name`, `start`, `interval`, `weekdays`, `snooze_until` |
| `completion` | `id`, `pet_id`, `task_id`, `date`, `who`, `note` |
| `visit` | `id`, `pet_id`, `date`, `reason`, `time`, `clinic`, `cost_cents`, `notes`, `follow_up`, `status` |
| `weight` | `id`, `pet_id`, `date`, `kg`, `note` |
| `next_id` | `id` only, greater than every imported record ID |

## Data file

The database is UTF-8 JSON. An empty version 1 snapshot looks like this:

```json
{"version": 1, "next_id": 1, "pets": [], "medications": [], "doses": [], "tasks": [], "completions": [], "visits": [], "weights": []}
```

Each array holds objects with exactly the fields in its CSV row, without
`type`. Positive integer IDs are unique across all arrays. `pet_id` identifies
the owner of each record. Dose and completion references must belong to that
pet. `next_id` preserves gaps after deletion. Unknown versions, duplicate JSON
keys, missing or extra fields and inconsistent references are errors.

- `archived` and `forced` are booleans. `birthdate`, `interval`, `day`, `end`,
  `supply_milli`, `snooze_until`, `cost_cents` and `follow_up` can be `null`.
  Absent text uses `""`. Dates and times are strings. Weekday lists are
  comma-separated lowercase names in Monday–Sunday order, `times` a
  comma-separated string of clock times.
- `pauses` is an increasing array of alternating disable and restart dates
  (comma-separated in CSV). An odd-length array means currently disabled.
- Counts, IDs, intervals, slot numbers and day-of-month values are integers.
  `*_milli` fields are integer thousandths of the medication unit: half a
  tablet is `500`. `debited_milli` records the actual stock reduction.
  `cost_cents` is an integer. `kg` is a decimal string. Calculations use
  integers for stock and weight differences, not binary floating point.

## Limitations and checks

- **Single writer, plaintext.** Have everyone use the same file, one writer
  at a time. There is no locking, encryption, syncing, background alarm or
  automatic backup. Protect the database and exports. Writes flush and
  `fsync` a temporary file beside the destination before atomic replacement.
  Database and export targets cannot be symlinks.
- **Not a substitute for veterinary advice.** The examples are fictional.
  The tracker checks recorded slots, not safe amounts, interactions or actual
  administration. A missing entry is not proof a dose was missed. Check with
  the household and your veterinarian if a dose is uncertain.
- Exit codes: `0` success (including empty views), `1` file, validation or
  business-rule error, `2` invalid command syntax. Run the focused tests with
  `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests.test_pawledger`.
