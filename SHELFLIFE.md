# ShelfLife

ShelfLife tracks food in your fridge, freezer, pantry or any other location.
There is no item limit, account, subscription or network access. Your inventory
and consumption history live in a plaintext JSON file. Run from the repository
root with Python 3.10+ and the standard library.

```sh
python3 -m shelflife add Milk --location fridge --qty 1000 --unit ml --price 4 --low-threshold 250
python3 -m shelflife open 1 --use-within 3
python3 -m shelflife use-first --limit 5
python3 -m shelflife shopping
```

These examples assume a new `./shelflife.json`. Use `--db PATH` to select
another file, `--json` for machine-readable output and `--today YYYY-MM-DD`
to override the local date. All three work before or after the command. Reading
a missing database shows an empty inventory; the first write creates it. The
parent directory must exist. See `python3 -m shelflife --help` or add `--help`
to any command.

## Reproducible demo

Run this Bash block from the repository root. It uses a private temporary
inventory, a fixed date and a CSV round trip. It removes only its demo files.
The milk's printed expiry is next week, but opening it makes it due today.

```bash
(
  set -eu
  export PYTHONDONTWRITEBYTECODE=1
  demo=$(mktemp -d ./shelflife/demo.XXXXXX)
  cleanup() {
    for name in stock.json items.csv restored.json; do
      if [ -f "$demo/$name" ]; then unlink "$demo/$name"; fi
    done
    rmdir "$demo"
  }
  trap cleanup EXIT
  stock() { python3 -m shelflife --db "$demo/stock.json" --today 2026-12-28 "$@"; }

  stock add Milk --location fridge --qty 1000 --unit ml --price 4 --low-threshold 250 \
    --added 2026-12-22 --expiry 2027-01-04
  stock open 1 --date 2026-12-25 --use-within 3
  stock use 1 --qty 700
  stock waste 1 --qty 50
  stock add Spinach --location fridge --expiry 2026-12-27
  stock add Peas --location freezer --expiry 2027-01-04
  stock add Tea --price 2
  stock use 4
  stock expiring
  stock use-first --limit 2
  stock shopping
  stock stats
  stock export "$demo/items.csv"
  python3 -m shelflife --db "$demo/restored.json" import "$demo/items.csv"
  cmp "$demo/stock.json" "$demo/restored.json"
)
```

Expected stdout (`cmp` is silent when the files match):

```text
added item 1
opened item 1
used item 1
wasted item 1
added item 2
added item 3
added item 4
used item 4
Expired (before 2026-12-28)
ID  NAME     LOCATION  CATEGORY  QTY  UNIT  EXPIRES     DAYS  STATUS
2   Spinach  fridge    -         1    pcs   2026-12-27  -1    active
Today
ID  NAME  LOCATION  CATEGORY  QTY  UNIT  EXPIRES     DAYS  STATUS
1   Milk  fridge    -         250  ml    2026-12-28  0     active
Within 7 days
ID  NAME  LOCATION  CATEGORY  QTY  UNIT  EXPIRES     DAYS  STATUS
3   Peas  freezer   -         1    pcs   2027-01-04  7     active
ID  NAME     LOCATION  CATEGORY  QTY  UNIT  EXPIRES     DAYS  STATUS
2   Spinach  fridge    -         1    pcs   2026-12-27  -1    active
1   Milk     fridge    -         250  ml    2026-12-28  0     active
ID  NAME  LOCATION  QTY  UNIT  LOW  REASON
1   Milk  fridge    250  ml    250  low
4   Tea   pantry    0    pcs   -    out
Through 2026-12-28
Location: freezer: 1  fridge: 2  pantry: 1
Status: active: 3  used: 1  wasted: 0
PERIOD  USED_VALUE  WASTED_VALUE  WASTE_RATE_PCT
30d     4.80        0.20          4.00
90d     4.80        0.20          4.00
all     4.80        0.20          4.00
PERIOD  UNIT  USED  WASTED  WASTE_RATE_PCT
30d     ml    700   50      6.67
30d     pcs   1     0       0.00
90d     ml    700   50      6.67
90d     pcs   1     0       0.00
all     ml    700   50      6.67
all     pcs   1     0       0.00
exported 4 items
imported 4 items
```

## Track a batch

Each command follows `python3 -m shelflife [--db PATH]`. Brackets indicate
optional arguments. All dates are strict `YYYY-MM-DD` calendar dates.

```text
add NAME [--location TEXT] [--category TEXT] [--qty N] [--unit TEXT]
         [--expiry DATE] [--opened DATE] [--use-within DAYS] [--price N]
         [--low-threshold N] [--note TEXT] [--added DATE]
show ID
update ID [--name NAME] [same field options as add]
open ID [--date DATE] [--use-within DAYS]
use ID [--qty N] [--date DATE]
waste ID [--qty N] [--date DATE]
delete ID
```

- Use one ID per batch. Buy another carton? Add a new item, even if its name
  matches one you still have. IDs increase and `add` never reuses deleted IDs.
  `add` also accepts `--name NAME` instead of the positional name.
- Defaults: `pantry`, `1` `pcs`, added today. Locations are trimmed and
  case-normalized; `fridge`, `freezer`, `pantry`, `other` and custom names
  all work. Categories and units are free text. `--quantity`, `--use-within-days`
  and `--date` are aliases for `--qty`, `--use-within` and `--added` on add/update.
- Quantities are positive plain decimals. Price is the **total** for the
  original batch, not a unit price. Price and low threshold may be zero but
  not negative. Use one currency per file. Omit unknown prices.
- The **effective expiry** is the earlier of the printed `--expiry` and
  `opened + use_within_days`. Either deadline works alone. The opening rule
  needs both an opening date and a positive whole number of days. Set the
  interval when adding the batch or supply it to `open` to set or replace it.
  Opening twice is rejected; use `update` to correct a mistake.
- `open`, `use` and `waste` default to today. An explicit date takes precedence
  over `--today`. `use` and `waste` subtract the specified amount, or all that
  remains if omitted. Each records a dated event. **The last recorded event
  determines final status**: waste 9 of 10, use the last 1, and the item is
  `used`. Both events still count in stats. Expiry alone never marks food wasted.
- `show` includes history. `update` changes only supplied fields. To clear an
  optional field, pass an empty string, e.g. `update 1 --expiry ''`. A quantity
  correction changes the remaining balance, not past events. A unit correction
  relabels all quantities without converting them. Finished batches cannot be
  restocked. `delete` permanently removes the item **and its history**.

## Find, prioritize and restock

```text
list [--location TEXT] [--category TEXT] [--status active|used|wasted|all] [--search TEXT]
expiring [--days N] [--today DATE]
use-first [--limit N] [--today DATE]
shopping [--today DATE]
stats [--today DATE]
```

- `list` defaults to active items. Location and category are exact matches;
  search looks for a substring of the name, category or note. Filters combine
  and ignore case. `list` and `use-first` sort by earliest effective expiry,
  breaking ties by lowest ID, undated items last. `use-first` ranks only active
  items, expired first. Its optional positive limit applies after sorting.
- `expiring` shows active items in three groups: before today, today, and
  tomorrow through today + N days inclusive. Default: 7 days; 0 omits future
  items. `EXPIRES` is the effective date. Negative `DAYS` means overdue.
- `shopping` lists each active batch at or below its own threshold (`low`).
  It also lists a name once (`out`) if a batch was fully used or wasted in
  the last 30 days and **no active batch** has that name. Names match across
  locations and units, ignoring case and outer whitespace. The latest finish
  date wins, then the highest ID. Suggestions sort by name, then ID.
- `--today` controls relative dates, event windows and default dates, not
  inventory reconstruction. Stock, location and status always reflect the
  current file, even when reporting on earlier consumption.

## Consumption and waste

`stats` counts all batches by location and status. It then sums events for the
last 30 days, last 90 days and all time through today. The 30-day window here
and in `shopping` includes today and the previous 29 dates; likewise 89 prior
dates for 90 days. Future events do not count in these windows or all time.

Quantities stay separate by exact unit label. For each priced batch, estimated
value is `price × quantity consumed in the period / original quantity`, split
between used and wasted events. Original quantity is the remaining balance
plus **all** events. Correcting the balance or price recalculates estimates.
Unpriced items count toward quantities but not value. Each waste percentage is
`100 × wasted / (used + wasted)` for that unit or for priced value, or `0.00`
when the denominator is zero. Values and percentages round half up to two
decimal places after aggregation.

With `--json`, `list`, `use-first` and `shopping` return `as_of` and `items`;
shopping rows include `reason`. `show` returns `item`. Rows include history,
`effective_expiry` and `days_left` (both `null` when undated). `expiring`
returns `as_of`, `days` and arrays `expired`, `today`, `within`. `stats`
returns `as_of`, `by_location`, `by_status` and `periods` (`30d`, `90d`, `all`)
with `by_unit`, `used_value`, `wasted_value` and `value_waste_rate_pct`.
Decimal quantities, money and percentages are strings, not binary floats.

## CSV and samples

```sh
python3 -m shelflife export items.csv
python3 -m shelflife --db restored.json import items.csv
python3 -m shelflife sample example.json
python3 -m shelflife --db example.json expiring --today 2026-12-28
```

`export` and `import` also accept `export-csv` and `import-csv`. UTF-8 CSV
uses one row per batch, including finished items. The full header is:

```csv
id,name,location,category,quantity,unit,expiry,opened,use_within_days,price,low_threshold,note,added,status,history
```

Only `name` and `quantity` are required. For example:

```csv
name,quantity,unit,location,expiry,added
Milk,1000,ml,fridge,2027-01-04,2026-12-22
"Beans, black",2,pcs,pantry,,2026-12-22
```

- Headers may be reordered but not repeated or unknown. Quote commas, double
  quotes and newlines using CSV rules. Missing or blank optional fields use
  `add` defaults, including `--today` for `added`.
- `quantity` is the **remaining** amount. `history` is a JSON array in one CSV
  cell, e.g. before CSV quoting: `[{"date":"2026-12-28","kind":"used","quantity":"0.5"}]`.
  Event kinds are `used` or `wasted`. Zero remaining requires history. Omitted
  status is derived; supplied status must agree with quantity and history.
- Import appends in row order. Positive explicit IDs must be unique across the
  file and destination. Blank or omitted IDs receive the next available counter
  value, without deduplication. Any error rejects the entire batch before save.
  Export requires `--force` to replace an existing CSV and cannot overwrite its
  database. Back up JSON to retain the next-ID counter after deletions.
- `sample [PATH] [--force]` (alias `demo`) writes six fixed items for a
  December 28, 2026 demo. `PATH` overrides `--db`. A valid empty database is
  allowed. `--force` replaces an entire non-empty inventory, never a corrupt one.

## Safety and exit codes

Keep backups and use one writer at a time. ShelfLife validates version 1 JSON
on load. Invalid UTF-8, broken JSON, unsupported versions, duplicate keys or
IDs, inconsistent records and invalid counters stop the command. Database and
output paths cannot be symlinks. Saves flush and `fsync` a same-directory
temporary file before atomic replacement. Exit codes: `0` success, `1` file,
database, import or inventory error, `2` invalid command syntax or arguments.
