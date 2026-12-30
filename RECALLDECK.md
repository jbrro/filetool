# RecallDeck

RecallDeck keeps flashcards, due dates and graded reviews in a local plaintext
JSON file. No account, subscription, energy bars or streaks. Run it from the
repository root with Python 3.10+ and the standard library.

```sh
python3 -m recalldeck add 'Capital of Kenya?' Nairobi --deck Geography --tags capitals,Africa
python3 -m recalldeck add 'Chemical symbol for iron?' Fe --deck Science
python3 -m recalldeck due
python3 -m recalldeck show 1
python3 -m recalldeck show 2
python3 -m recalldeck review --grades '1:good,2:again'
python3 -m recalldeck stats
```

These commands assume a new `./recalldeck.json`. `--db PATH` selects another
file, `--today YYYY-MM-DD` overrides the local date and `--json` switches to
machine-readable output. All three flags work before or after the command.
Reading a missing database shows an empty collection. The first write creates
the file; its parent directory must exist. Run `python3 -m recalldeck --help`
or add `--help` to any command.

## Reproducible demo

Run this Bash block from the repository root. On December 30, 2026, card 1 is
overdue, cards 2 and 3 are new, card 4 is still scheduled for January and card
5 is suspended. Reveal the first answer, preview a batch, then save it. The
last two commands compare the restored JSON and CSV byte for byte.

```bash
(
  set -eu
  export PYTHONDONTWRITEBYTECODE=1
  demo=$(mktemp -d ./recalldeck/demo.XXXXXX)
  cleanup() {
    for name in cards.json cards.csv copy.json copy.csv; do
      if [ -f "$demo/$name" ]; then unlink "$demo/$name"; fi
    done
    rmdir "$demo"
  }
  trap cleanup EXIT
  study() { python3 -m recalldeck --db "$demo/cards.json" --today 2026-12-30 "$@"; }

  study sample
  study due
  study show 1
  study review --grades '1:good,2:again,3:easy' --dry-run
  study review --grades '1:good,2:again,3:easy'
  study stats
  study export "$demo/cards.csv"
  study import "$demo/cards.csv" --db "$demo/copy.json"
  study export "$demo/copy.csv" --db "$demo/copy.json"
  cmp "$demo/cards.json" "$demo/copy.json"
  cmp "$demo/cards.csv" "$demo/copy.csv"
)
```

Expected stdout (both `cmp` commands are silent on success):

```text
sampled 5 cards
ID  DECK       DUE         STATUS  FRONT                      TAGS
1   Geography  2026-12-29  active  Capital of Kenya?          capitals
2   Geography  2026-12-30  new     Which ocean borders Peru?  oceans
3   Science    2026-12-30  new     Chemical symbol for iron?  elements
Card 1: Geography (active)
Front: Capital of Kenya?
Back: Nairobi
Tags: capitals
Created: 2026-12-28  Due: 2026-12-29  Interval: 1d  Ease: 2.50
Repetitions: 1  Lapses: 0  Last grade: 4
DATE        GRADE  BEFORE  AFTER
2026-12-28  4      0       1
Dry run: no changes saved.
ID  GRADE  BEFORE  AFTER  NEXT DUE
1   4      1       6      2027-01-05
2   0      0       1      2026-12-31
3   5      0       1      2026-12-31
ID  GRADE  BEFORE  AFTER  NEXT DUE
1   4      1       6      2027-01-05
2   0      0       1      2026-12-31
3   5      0       1      2026-12-31
As of 2026-12-30
DECK       TOTAL  PAUSED  TODAY  OVERDUE  NEW  MATURE  RETENTION      NEXT 7D  NEXT 14D
Geography  3      1       0      0        1    0       66.67% (2/3)   2        2
Science    2      0       0      0        0    1       100.00% (5/5)  1        2
Total      5      1       0      0        1    1       87.50% (7/8)   3        4
exported 5 cards
imported 5 cards
exported 5 cards
```

## Manage cards

Each command follows `python3 -m recalldeck [--db PATH]`. Brackets indicate
optional arguments. IDs are positive integers. Dates are strict `YYYY-MM-DD`
calendar dates.

```text
add FRONT BACK [--deck NAME] [--tags TAGS | --tag TAG ...] [--due DATE]
list [--deck NAME] [--tag TAG] [--search TEXT] [--due | --suspended | --active]
due [--deck NAME] [--tag TAG] [--search TEXT]
show ID
edit ID [--front TEXT] [--back TEXT] [--deck NAME] [--tags TAGS | --tag TAG ...]
suspend ID
resume ID
delete ID (--yes | --confirm-id ID)
decks
stats
```

- `add` also accepts `--front TEXT --back TEXT`. Both faces must be nonblank;
  tabs and line breaks are preserved. The default deck is `Default`. New cards
  are created today and due today unless you choose a later initial date.
- Decks and tags are nonempty single-line labels. Use `--tags 'one,two'` or
  repeat `--tag` for individual labels, including ones containing commas. Tags
  must be distinct ignoring case. `edit` replaces only supplied fields;
  `--tags ''` clears tags. Moving a card keeps its schedule and reviews.
- Text `list` and `due` show prompts, not answers. `show` reveals the answer,
  schedule and history. `list` includes suspended cards and sorts by ID.
  `list --due` and `due` select active cards due **on or before** today;
  `due` sorts by due date then numeric ID. Filters combine. Deck and tag
  matches are exact, search matches a substring on either face, and all
  three filters ignore case.
- `suspend` removes a card from the queue and forecast. `resume` restores it
  without moving the date, so it may be overdue. `delete` permanently removes
  the card **and its history**. Confirm with `--yes` or repeat the ID, for
  example `delete 12 --confirm-id 12`. New cards don't reuse deleted IDs.

## Review and scheduling

```sh
python3 -m recalldeck review --grades '1:good,2:0' --dry-run
printf '%s\n' '2:again' '3:easy' > grades.txt
python3 -m recalldeck review --grades '1:good' --grades-file grades.txt
```

Supply `--grades`, `--grades-file PATH` or both. Use comma- or newline-separated
`ID:GRADE` pairs in a UTF-8 file. Inline pairs come first, then file pairs;
blank lines are ignored. The batch never prompts. `--dry-run` shows the same
next dates without touching the database. A bad pair, missing or suspended
card, duplicate ID across the batch, or impossible date rejects **all** grades.
Early reviews and separate reviews on the same day are allowed. Don't backdate
a grade before creation or the previous review of that card.

| Grade | Name | Result | Ease change |
|---|---|---|---|
| 0 | `again` | Forgot | −0.80 |
| 1 | | Incorrect, recognized the answer | −0.54 |
| 2 | | Incorrect, close | −0.32 |
| 3 | `hard` | Correct with effort | −0.14 |
| 4 | `good` | Correct | 0 |
| 5 | `easy` | Immediate recall | +0.10 |

Names ignore case. RecallDeck uses these SM-2-style rules:

1. New cards have interval 0 days, ease 2.50, no last grade, zero consecutive
   passes (`repetitions`) and zero failures (`lapses`).
2. Grades 0–2 reset repetitions to zero, add one lapse and schedule tomorrow.
   Grades 3–5 add one repetition. The first pass schedules 1 day, the second
   6 days, then `round(previous interval × previous ease)` days. Python rounds
   exact halves to the nearest even integer. After a failure the ladder restarts.
3. Add the new interval to the **review date**, not the previous due date.
   Apply the grade's ease change, round to two decimals and clamp to 1.30–3.00.
   Save the date, card ID, numeric grade and both intervals in review history.

## Read the reports

`decks` counts all, active and suspended cards by deck name as written. `stats`
shows each deck and the collection as a whole:

- **Total**, **new** (never graded) and **mature** (interval at least 21 days)
  include suspended cards. A failed first review still counts as a review.
- **Today** means due exactly today. **Overdue** means due earlier. Both
  exclude suspended cards. Neither reading nor missing a date changes a card.
- **Retention** is passes divided by all recorded reviews through today, not
  an average of deck percentages. It follows cards to their current decks and
  includes past reviews of paused cards. No grades displays `-` (`null` in
  JSON), not 0%. In the demo, five previous passes plus two of three new
  passes give 7/8, or 87.50%.
- **Next 7d** and **next 14d** count active due dates from tomorrow through
  day 7 and day 14 inclusive. These windows overlap. Each card counts once;
  the forecast doesn't guess future answers. `--today` changes date comparisons
  and the retention cutoff, not the saved schedule or membership of the deck.

`--json` works on every command. Read-only reports include `as_of`. `list`
and `due` return `cards` with both faces, `show` returns `card` and `history`,
and `decks` returns `decks`. `stats` returns `decks` and `total`; each summary
includes `reviews`, `passed`, `retention_pct`, `forecast_7d`, `forecast_14d`
and a daily `forecast` map including zero-count days. `review` returns
`dry_run` and `reviews` with the proposed or saved `due` dates.

## CSV and samples

```sh
python3 -m recalldeck export cards.csv
python3 -m recalldeck --db restored.json import cards.csv
python3 -m recalldeck sample example.json
python3 -m recalldeck --db example.json --today 2026-12-30 due
```

`export` and `import` also accept `export-csv` and `import-csv`. Here is a
complete CSV with one reviewed card:

```csv
type,id,deck,front,back,created,due,tags,interval,ease,repetitions,lapses,last_grade,suspended,date,grade,interval_before,interval_after
card,1,Geography,Capital of Kenya?,Nairobi,2026-12-28,2026-12-29,"[""capitals""]",1,2.5,1,0,4,false,,,,
review,1,,,,,,,,,,,,,2026-12-28,4,0,1
```

- UTF-8, optional BOM on input. Supply every header once in any order, the
  full number of columns and empty unused cells. Use CSV quoting for commas,
  quotes and line breaks.
- `card` rows supply `id` through `suspended`. `tags` is a JSON string array
  (`[]` for none). Intervals and counts are nonnegative integers; `ease` is
  numeric. Leave `last_grade` empty only for ungraded cards. Use lowercase
  `true` or `false` for suspension.
- `review` rows use `id` for the card ID and the last four columns for review
  data. Supply the complete history, in order per card, after its card row.
  Grades are numeric. The stored intervals and final schedule must agree with
  replaying those grades. Reviews cannot attach to preexisting cards.
- A single optional `next_id` row uses only `type` and `id`. It preserves a
  counter gap after deletions. Its ID must exceed every imported card ID.
  Import keeps the larger of the two databases' counters.
- Import appends without renumbering. A duplicate card ID within the CSV or
  against the destination rejects the entire batch. Export writes cards by
  ID, then reviews in recorded order, then the counter if needed. Importing
  into a new file and re-exporting gives identical CSV bytes. Export requires
  `--force` to replace an existing file and cannot overwrite its own database.
- `sample [PATH] [--force]` creates five fixed cards across two decks. `PATH`
  overrides `--db`. An existing database requires `--force`, which replaces
  the entire database **only if it is valid**.

## Safety and exit codes

Keep backups and use one writer at a time. Files are not encrypted. RecallDeck
checks version 1 JSON, unique keys and IDs, field types, dates, history and the
next-ID counter. A corrupt database stops the command; restore a known good
copy rather than forcing a write. Database and output paths cannot be symlinks.
Saves and exports flush and `fsync` a temporary file beside the destination
before atomic replacement.

Exit codes: `0` success (including an empty queue), `1` business, data or file
error, `2` invalid CLI syntax. Run `python3 -m unittest tests.test_recalldeck`
for the focused suite.
