# GiftStash

GiftStash keeps gift ideas, buy-by dates, hiding places and a record of what
you actually gave in one local JSON file. No account, network or spreadsheet
required. Run it from the repository root with Python 3.10+ and the standard
library. There's nothing to install.

Add someone once. When you spot a gift, all you need is their name and a title:

```sh
python3 -m giftstash add 'Sam Lee' --birthday 02-29 --budget 40
python3 -m giftstash idea 'Sam Lee' 'Pocket watercolor kit'
python3 -m giftstash idea 'Sam Lee' 'Trail map' --price 14.95 --source 'Museum shop' --why 'Planning a hike' --occasion birthday
python3 -m giftstash upcoming --days 90
python3 -m giftstash show 'Sam Lee'
```

The default file is `./giftstash.json`. Reading a missing file shows an empty
collection. The first write creates the file; its parent directory must exist.
Use `--db PATH` for another file, `--today YYYY-MM-DD` to override the local
date and `--json` for machine-readable output. All three work **before or
after** any command. Try `python3 -m giftstash --help` or `--help` on a command.

## Reproducible demo

Run this Bash block from the repository root. On December 28, Maya's buy-by
date has passed, Leo's gift is over budget and Nora has no ideas. Capture a
possible repeat, give Maya the sketchbook instead, then round-trip the entire
collection through CSV. The block cleans up its temporary files.

```bash
(
  set -eu
  export PYTHONDONTWRITEBYTECODE=1
  demo=$(mktemp -d)
  cleanup() {
    for name in gifts.json gifts.csv copy.json copy.csv; do
      if [ -f "$demo/$name" ]; then unlink "$demo/$name"; fi
    done
    rmdir "$demo"
  }
  trap cleanup EXIT
  gifts() { python3 -m giftstash --db "$demo/gifts.json" --today 2026-12-28 "$@"; }

  gifts sample
  gifts list
  gifts upcoming
  gifts idea Maya 'Ceramic pour over' --price 27.50 --occasion birthday
  gifts status 2 shortlisted
  gifts status 2 bought --price 15.20 --hide 'Blue suitcase'
  gifts status 2 wrapped
  gifts status 2 given
  gifts history Maya
  gifts stats
  gifts export "$demo/gifts.csv"
  gifts import "$demo/gifts.csv" --db "$demo/copy.json"
  gifts export "$demo/copy.csv" --db "$demo/copy.json"
  cmp "$demo/gifts.json" "$demo/copy.json"
  cmp "$demo/gifts.csv" "$demo/copy.csv"
)
```

Expected stdout (both `cmp` checks are silent on success):

```text
sampled 3 people
PERSON  STATUS  NEXT        OCCASION      IDEAS
Maya    active  2027-01-02  birthday      1
Leo     active  2027-01-09  housewarming  1
Nora    active  2027-01-22  anniversary   0
DATE        IN   PERSON  OCCASION      BUY BY      BUDGET  SPENT   IDEAS  FLAGS
2027-01-02  5d   Maya    birthday      2026-12-23  $45.00  $0.00   1      BUY OVERDUE
2027-01-09  12d  Leo     housewarming  2027-01-02  $30.00  $32.50  1      BOUGHT, OVER BUDGET
2027-01-22  25d  Nora    anniversary   2027-01-08  $75.00  $0.00   0      NO IDEAS
idea 4 for Maya: Ceramic pour over (idea)
WARNING: Possible repeat: already gave 'Ceramic pour-over' to Maya on 2026-01-02 (birthday).
idea 2 for Maya: Pocket sketchbook (shortlisted)
idea 2 for Maya: Pocket sketchbook (bought)
idea 2 for Maya: Pocket sketchbook (wrapped)
idea 2 for Maya: Pocket sketchbook (given)
DATE        ID  PERSON  OCCASION  PRICE   TITLE
2026-12-28  2   Maya    birthday  $15.20  Pocket sketchbook
2026-01-02  1   Maya    birthday  $28.00  Ceramic pour-over
As of 2026-12-28
Ideas: idea 1, shortlisted 0, bought 1, wrapped 0, given 2, dropped 0
Spent: $75.70  This year: $75.70  Average given: $21.60
PERSON  SPENT
Maya    $43.20
Leo     $32.50
Nora    $0.00
OCCASION      SPENT
birthday      $43.20
housewarming  $32.50
Occasions: 3 in 30 days, 3 in 90 days
No live ideas: Nora
OVER BUDGET: Leo / housewarming / Linen tea towels: $32.50 vs $30.00
exported 3 people
imported 3 people
exported 3 people
```

## People and occasions

Each command follows `python3 -m giftstash`. Brackets mark optional arguments.
Use names for people and the positive integer **idea ID** printed on capture
for status changes. Quote names or other text containing spaces.

```text
add NAME [--relationship TEXT] [--notes TEXT] [--budget AMOUNT]
         [--birthday MM-DD|YYYY-MM-DD] [--birthday-lead DAYS] [--birthday-budget AMOUNT]
edit NAME [--name NEW_NAME] [any optional add fields]
archive NAME
unarchive NAME
remove NAME --yes
occasion NAME LABEL MM-DD|YYYY-MM-DD [--lead DAYS] [--budget AMOUNT] [--replace]
remove-occasion NAME LABEL --yes
```

- Names are unique even among archived people. Lookups ignore case and
  surrounding whitespace. Renaming keeps ideas, occasions and history linked.
  `edit` changes only supplied fields. Use `''` to clear relationship, notes,
  budget, birthday or its budget override. Clearing a birthday resets its lead
  to 14 days and clears its override too. Notes and `--why` can span lines.
- `archive` hides someone from `list`, `upcoming` and `stats` unless you use
  `--all`. Other commands still work. **`remove NAME --yes` permanently deletes
  that person and all their ideas, occasions and given history.** Normal adds
  do not reuse deleted IDs.
- A birthday creates a recurring `birthday` occasion automatically. A full
  birth date also shows the age they'll turn; the birth year cannot place
  the date in the future. Manage this reserved label with `edit`.
- For custom occasions, `MM-DD` repeats every year; `YYYY-MM-DD` happens
  once. For example, `occasion Sam anniversary 06-15 --lead 21` and
  `occasion Sam wedding 2027-08-21 --budget 100`. **February 29 is observed
  on February 28 in non-leap years** for all annual dates. A one-off must be
  a real calendar date and never rolls forward.
- Each custom label is unique per person, ignoring case. `--replace` sets
  the full schedule again, including defaults for omitted settings. Removing
  one keeps the idea tags and gift history. Buy-by is the observed date minus
  the lead (nonnegative whole days, default 14), even across a year boundary.
- Enter money as `0`, `12`, `12.5` or `12.50`, without a currency symbol,
  commas, sign or exponent. Values are stored as integer cents. A zero budget
  is different from no limit. The occasion budget overrides the person's
  default; `-` in a money column means unknown or unset.

## Capture and give

```text
idea NAME TITLE [--price AMOUNT] [--source TEXT] [--why TEXT] [--detail TEXT] [--occasion LABEL]
status ID shortlisted
status ID bought|wrapped [--price AMOUNT] [--hide PLACE] [--date YYYY-MM-DD] [--occasion LABEL]
status ID given [--price AMOUNT] [--date YYYY-MM-DD] [--occasion LABEL]
status ID dropped
```

- `--source` is a shop, link or where you saw it. `--detail` can hold size or
  color. `--occasion` is a free tag, not a scheduling command: try `birthday`,
  `christmas`, `anniversary`, `thank-you`, `wedding`, `host`, `other` or any
  custom label. Use the schedule's label to match purchases to reminders.
- Move forward through `idea → shortlisted → bought → wrapped → given`.
  Skips are fine, so you can buy immediately or enter a past gift directly.
  Any live idea can instead become `dropped` (abandoned or returned). Both
  `dropped` and `given` are final. There's no reset or silent backward move.
- Capture price is an estimate, **not** a payment. The first move to bought,
  wrapped or given requires `--price`; use `0` for a free gift. Wrapping
  retains the paid price and hiding place unless you change them. `--date`
  sets the first purchase date or the date given, defaulting to today.
  Neither can be in the future, and giving cannot predate a recorded purchase.
- `given` records one history entry. Its actual price defaults to the paid
  price; its occasion defaults to the idea tag or `other`. Override both at
  handoff if needed. For example, `status 4 given --price 24.99 --occasion host
  --date 2026-12-12` can backfill a gift without inventing a purchase date.
- Capture, shortlist and purchase (including straight to wrapped) warn about
  similar titles already given **to that person**. Matching folds Unicode and
  case, ignores spacing and punctuation in words, and also accepts at least
  two shared words covering two thirds of the distinct words in both titles
  combined. These are hints, not proof: the command succeeds. JSON includes a
  `warnings` array on `idea` and `status`, empty if there's no warning.

## Views and spending

```text
list [--all]
show NAME
ideas [--person NAME] [--status STATUS] [--occasion LABEL] [--max-price AMOUNT]
upcoming [--days N] [--all]
history [NAME]
stats [--all]
search QUERY
```

- `list` shows the next occasion and number of live ideas per person. Live
  means `idea`, `shortlisted`, `bought` or `wrapped`, regardless of tag.
  `show` groups ideas by status and includes notes, hiding places, schedules,
  total spent and gift history. `history` is newest first.
- `ideas` combines filters. Price means actual, then paid, then estimated;
  `--max-price` is inclusive and excludes unknown prices. For given ideas,
  the occasion shown and filtered is the actual one. `search` matches a
  case-insensitive substring in people, relationships, notes and idea details;
  a person match also returns their ideas.
- `upcoming` lists occurrences in date order over **N days including today**
  (default 30; `--days 1` means just today). `NO IDEAS` means zero live ideas.
  Matching bought/wrapped items count toward the next occurrence only. A
  matching gift already given counts if given on or after buy-by and for the
  same occurrence, not a prior year. `BUY OVERDUE` means buy-by has passed
  with neither kind of match. `OVER BUDGET` compares their combined cost with
  the effective budget. Matches use the person and case-insensitive tag;
  untagged purchases don't clear reminders.
- `stats` shows status counts, all-time spending by person and occasion,
  this year's spending, the average **given** price (nearest cent, halves up),
  30/90-day occasion counts and people without live ideas. Bought and wrapped
  items count at paid price; giving replaces that amount with actual cost,
  never counting it twice. Spending falls in the purchase year, or the given
  year if no purchase was logged. Estimates and dropped items don't count.
  Untagged purchases group under `other` but use the person's budget, even
  if an occasion is named `other`. Each individual purchase or gift above its
  **current** effective budget is flagged, even for past occasions.
- All reads include `as_of` in JSON. `list`, `ideas`, `upcoming` and `history`
  return `people`, `ideas`, `occasions` and `history` arrays respectively.
  `show` includes an `ideas` object keyed by status. `stats` includes
  `ideas_by_status`, `by_person_cents`, `by_occasion_cents` and `over_budget`.
  Monetary fields ending in `_cents` are integers or `null`.

## Data and CSV

```text
sample [PATH] [--force]
export PATH [--force]
import PATH
```

`sample` creates three people with dates relative to today. A positional
path overrides `--db`. Replacing a non-empty collection requires `--force`;
even then the existing file must be valid. `export-csv` and `import-csv`
are aliases for `export` and `import`.

The UTF-8 JSON file is one object with `version: 1`, `next_person_id`,
`next_idea_id` and four arrays: `people`, `occasions` (custom only), `ideas`
and `history`. Each array holds the corresponding records described below.
Names and IDs must be unique in their respective collections, both counters
must exceed the corresponding IDs, and all references must resolve. Each
given idea has exactly one gift record; no other idea may have one. Optional
text uses `""`; absent prices, budgets and purchase dates use `null`.

CSV is UTF-8 (optional BOM on input). The header is:

```csv
type,id,name,relationship,birthday,notes,budget_cents,birthday_lead,birthday_budget_cents,archived,person_id,label,when,lead,title,estimate_cents,source,why,detail,occasion,status,bought_on,paid_cents,hiding,idea_id,given_on,actual_cents,next_person_id,next_idea_id
```

Supply every column exactly once, in any order. Use the full row width, empty
unused or null cells, standard CSV quoting, and **integer cents** rather than
decimal prices. Row order doesn't matter. `type` selects these fields:

- `person`: `id` through `archived`, including `birthday_lead` (14 by default)
  and lowercase `true` or `false` for `archived`.
- `occasion`: `person_id`, `label`, `when`, `lead`, `budget_cents`.
- `idea`: `id`, `person_id`, and `title` through `hiding`. Dates for purchases
  and gifts use `YYYY-MM-DD`. Keep `paid_cents` and `bought_on` together.
- `gift`: `idea_id`, `given_on`, `occasion`, `actual_cents`.
- `counters`: exactly one row with `next_person_id` and `next_idea_id`, even
  for an empty export. This preserves gaps after deletions.

Import validates the entire self-contained batch before appending. It won't
attach rows to existing people, renumber IDs or merge duplicates. A conflict,
invalid record or future transaction rejects the whole batch without writing.
The larger counter of each kind wins. Exporting, importing into a fresh file
and re-exporting reproduces GiftStash's JSON and CSV byte for byte. Export
requires `--force` to replace a file and cannot replace the database.

## Safety and limitations

- Use **one writer at a time** and keep backups. JSON and CSV are plaintext,
  including private notes and hiding places. Use a private directory and
  remember that shell history can also retain command arguments. There's no
  sync, exchange-rate conversion or background notification service.
- Saves and exports flush and `fsync` a temporary file beside the destination
  before atomic replacement. Database and output paths cannot be symlinks.
  Corrupt files, duplicate JSON keys and unsupported versions stop the command.
  `--today` also applies to validation: don't set it before stored purchases,
  gifts or known birth dates. Restore a backup rather than forcing bad data.
- Exit codes: `0` success (including warnings and empty views), `1` file,
  data or business error, `2` invalid command-line usage. Errors go to stderr.
  Run `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests.test_giftstash`
  for the focused tests.
