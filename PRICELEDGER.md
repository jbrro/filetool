# PriceLedger

Is the bigger bag really cheaper? PriceLedger compares a shelf price with what
you normally pay, even when the pack size changes. It keeps products, receipts
and a shopping list in one local JSON file. No account, network or installation
required. Run it from the repository root with Python 3.10+ and the standard
library.

```sh
python3 -m priceledger add Oats weight --brand 'Mill House' --category Pantry --target 0.42
python3 -m priceledger log Oats Market 2.40 500 g
python3 -m priceledger check Oats 3.15 750 g --store Corner
python3 -m priceledger want Oats 1 kg
python3 -m priceledger estimate
```

`log` records a purchase. `check` is read-only: it won't change your usual
price or inflate your spend. The target above is **$0.42 per 100g**, not per bag.

The default file is `./priceledger.json`. Reading a missing file shows an empty
book. The first write creates it; the parent directory must exist. `--db PATH`,
`--today YYYY-MM-DD` (instead of the local date) and `--json` work **before or
after** any command. A later `--db` or `--today` wins. Start with
`python3 -m priceledger --help` or add `--help` to a command.

## Reproducible demo

Run this Bash block from the repository root. The 750g offer meets the target,
the six-pack is nothing special, and the smaller bag marked as a promotion
actually costs more per 100g. Apples have no price yet, so the basket covers
only three items. The demo uses a fixed date and cleans up its temporary files.

```bash
(
  set -eu
  export PYTHONDONTWRITEBYTECODE=1
  demo=$(mktemp -d)
  cleanup() {
    for name in prices.json prices.csv copy.json copy.csv; do
      if [ -f "$demo/$name" ]; then unlink "$demo/$name"; fi
    done
    rmdir "$demo"
  }
  trap cleanup EXIT
  prices() { python3 -m priceledger --db "$demo/prices.json" --today 2027-01-02 "$@"; }

  prices sample
  prices list
  prices check Oats 3.15 750 g --store Market
  prices check Seltzer 3.96 330 ml --pack 6
  prices estimate
  prices log Oats Corner 2.40 400 g --promo
  prices export "$demo/prices.csv"
  prices import "$demo/prices.csv" --db "$demo/copy.json"
  prices export "$demo/copy.csv" --db "$demo/copy.json"
  cmp "$demo/prices.json" "$demo/copy.json"
  cmp "$demo/prices.csv" "$demo/copy.csv"
)
```

Expected stdout (both `cmp` checks are silent on success):

```text
sampled 5 products
PRODUCT  PER    OBS  USUAL   LOW    STORE      LOW DATE    LAST   TARGET
Apples   100g   0    -       -      -          -           -      -
Eggs     each   2    $0.27   $0.24  Corner     2026-12-31  $0.24  $0.25 met
Milk     100ml  2    $0.215  $0.19  Market     2026-12-30  $0.19  $0.20 met
Oats     100g   4    $0.49   $0.40  Market     2026-09-29  $0.54  above $0.42
Seltzer  100ml  1    $0.20   $0.20  Warehouse  2026-12-26  $0.20  -
Oats at Market: $3.15 for 750 g = $0.42/100g (below usual)
Usual: $0.49 (-14.29%)  Low: $0.40 (+5.00%) at Market on 2026-09-29
Target: $0.42 met
Seltzer: $3.96 for 6 x 330 ml = $0.20/100ml (about usual)
Usual: $0.20 (0.00%)  Low: $0.20 (0.00%) at Warehouse on 2026-12-26
Target: -
PRODUCT  WANT     BASE QTY  BEST   USUAL  BEST STORE
Apples   500 g    500 g     -      -      no history
Eggs     12 each  12 each   $2.88  $3.24  Corner
Milk     2 packs  4000 ml   $7.60  $8.60  Market
Oats     1 kg     1000 g    $4.00  $4.90  Market
Known items: 3/4  Best: $14.48  Usual: $16.74
STORE   COVERED  SUBTOTAL  MISSING
Corner  3/4      $17.48    Apples
Market  3/4      $15.20    Apples
logged Oats at Corner: $2.40 for 400 g = $0.60/100g
WARNING: Possible shrinkflation: new size 400 g vs 450 g on 2026-12-28; unit price rose from $0.54 to $0.60 per 100g.
exported 5 products
imported 5 products
exported 5 products
```

## Products and purchases

Each command follows `python3 -m priceledger`. Brackets mean optional. Quote
names and other arguments containing spaces.

```text
add NAME KIND [--brand TEXT] [--category TEXT] [--target AMOUNT] [--notes TEXT]
edit NAME [--name NEW_NAME] [--kind KIND] [any optional add fields]
archive NAME
unarchive NAME
remove NAME --yes
log NAME STORE PRICE QTY UNIT [--pack N] [--date YYYY-MM-DD] [--promo] [--note TEXT]
```

- Product names are unique even in the archive. Lookups ignore case and
  surrounding whitespace. A brand doesn't disambiguate a name: use distinct
  names for products you don't want to compare. Store names are free text;
  grouping ignores case but each receipt retains its spelling. Names, stores,
  brand and category are single-line labels. Notes may include tabs and lines.
- `edit` changes only supplied fields. Pass `''` to clear brand, category,
  target or notes. Renaming preserves history and the shopping item. A kind
  change must remain compatible with all stored units.
- Archiving hides the product from `list`, `deals` and `estimate` unless
  `--all` is supplied. Explicit lookups still work. **`remove NAME --yes`
  permanently deletes the product, its observations and its shopping item.**
- Enter the **whole pack price actually paid**, after any discounts. Use
  positive decimal dollars with a leading digit and at most two decimal
  places, e.g. `0.89`, not `$0.89`. Use the same format for a target, but
  per comparison unit. `--promo` and `--note` are descriptive only.
- The date defaults to today. Backdating is fine; future observations are
  rejected, including when reading a file or importing CSV. Use `--today` at
  least as late as your latest purchase. Within a date, higher observation ID
  means later, regardless of file order.

### Units and multipacks

| KIND | Accepted units and exact conversions | Comparison unit |
|---|---|---|
| `weight` | `g`, `kg` = 1000 g, `oz` = 28.349523125 g, `lb` = 453.59237 g | 100g |
| `volume` | `ml`, `l` = 1000 ml, `fl-oz` = 29.5735295625 ml (US fluid ounce) | 100ml |
| `count` | `each` or `count` | each |

`QTY` is the positive quantity **per container**. `--pack N` is a positive
integer multiplier, default 1. With an existing volume product, `log Seltzer
Market 3.96 330 ml --pack 6` records $3.96 for 1980 ml, or $0.20/100ml.
For a dozen eggs, use `12 each`. Counts and numbers of packs must be whole.
Weight and volume accept decimal quantities such as `0.75 kg`. CLI unit names
ignore case. Do not use thousands separators, signs or exponents. Quantities
and integer fields allow up to 50 digits (money: 48 digits before the point).

The total base quantity is `QTY × conversion factor × N`. Divide the total
price by the number of comparison units in that quantity. Prices paid and
targets are integer cents. Decimal inputs become exact integer ratios; even
repeating results are compared without floating point or intermediate rounding.

### Shrinkflation guard

`log` warns, but still saves the purchase, when **all** of these are true:

1. The total converted pack quantity has never appeared in this product's
   existing history, including other stores, units, multipacks and later dates.
2. There is a previous observation by date then ID, and the new unit price
   is strictly higher than that previous unit price.
3. The new pack price is **at most 105%** of the previous pack price. This
   includes unchanged prices and any decrease.

For example, 500g and two 250g containers are the same size. A backfilled
receipt is compared with its chronological predecessor, not with a future
purchase. The JSON `warnings` array is empty when nothing fires. This is a
prompt to look closer, not proof of a manufacturer's change.

## Checking prices and reading history

```text
check NAME PRICE QTY UNIT [--pack N] [--store STORE]
list [--all]
show NAME
stores
deals [--all] [--check NAME PRICE QTY UNIT [--pack N] [--store STORE]]
search QUERY
stats [--stale-days N]
```

The **usual** price is the median of all observed unit prices for the product,
including promos. Each observation has one vote. For an even count, average
the two middle prices. Low and high are the minimum and maximum. On a tied
low, use the most recent matching store and date for the best-store label.

`check` compares against the entire history, not just the optional named
store. Percentages are `100 × (offer − reference) / reference`, separately
for usual and low. A negative percentage means cheaper. The first matching
verdict wins:

| Verdict | Rule |
|---|---|
| `no history` | No purchases yet; the target comparison still works |
| `cheapest ever` | Strictly below the historic low |
| `most expensive` | Strictly above the historic high |
| `below usual` | Less than 95% of usual |
| `above usual` | More than 105% of usual |
| `about usual` | Everything else, including both band endpoints unless a new record |

A tie isn't a new record. With a single observation, the same unit price is
`about usual`. Meeting the target means **at or below**, independent of verdict.

- `list` (alias `products`) shows observation counts, usual, lowest and latest
  unit prices, the low's store and date, and the latest price's target status.
- `show` adds full history newest first, per-store counts, medians, lows and
  latest prices, and a 90-day trend. The recent median covers today through
  89 days ago; the prior median covers 90 through 179 days ago. Change is
  relative to the prior median and unavailable if either window is empty.
- `stores` counts distinct products and observations. Each store gets one
  cheapest credit per product for which it ever matched the all-time low.
  Tied stores each get credit, repeated lows at one store don't multiply it.
- `deals` includes the most recent price if it meets the target **or** is no
  more than 105% of the all-time low (including that observation). A first
  purchase qualifies as its own low. `--check` also tests one hypothetical
  offer, shown separately if it qualifies. Neither command saves shelf prices.
- `search` matches a case-insensitive substring of product name, brand,
  category, product notes, store or receipt note. It includes archived products
  and shows matching observations. `stores` and historical statistics also
  include archived purchases.
- `stats` reports product, observation and store counts, total spend (sum of
  whole pack prices), and product counts, observations and spend by category.
  Rises and falls use the same two windows as `show`, largest percentage move
  first in each direction. Stale means active with no purchase ever or none
  in the last N days including today (default 90; age exactly N is stale).

**Estimated savings** sum `max(usual − actual unit price, 0) × comparison units
in the pack` over all receipts. For example, 500g at $0.40/100g instead of
$0.49/100g saves `5 × $0.09 = $0.45`. Above-usual purchases don't subtract
from savings. This uses the current lifetime median, not just the history
available on the purchase date, so the estimate can change as you log more.

## Shopping list

```text
want NAME QTY [UNIT|packs]
estimate [--all]
check-off NAME
clear --yes
```

`want` saves one entry per product; repeating it **replaces** the desired
quantity. The unit defaults to `g`, `ml` or `each`. Other compatible units
work too. `want Milk 2 packs` means twice the **latest logged total pack
size** at estimation time. That same quantity is priced at every store, even
if different pack sizes earned the lowest unit prices.

`estimate` multiplies requested quantities by each product's all-time lowest
and median unit prices. Each store with relevant history also gets a subtotal
using its own lowest unit prices. Check coverage before comparing stores:
missing items are named and excluded, never priced from a target or another
store. These are proportional estimates, not whole-pack checkout totals.
`check-off` removes one item; `clear --yes` clears the entire list, including
archived items. Neither records a purchase or changes history.

## Sample, CSV and storage

```text
sample [PATH] [--force]
export PATH [--force]
import PATH
```

`sample` creates five products and a shopping list relative to today, at PATH
if supplied or in the selected database. Replacing a non-empty valid book
requires `--force`. `export` (alias `export-csv`) needs `--force` to replace
an existing CSV and cannot target the database. `import` (alias `import-csv`)
appends a complete batch without renumbering. Use a fresh database for a restore.

CSV is UTF-8 with a header, comma delimiters and standard double-quote escaping.
Import accepts an optional UTF-8 BOM and reordered columns. The exact header is:

```text
type,id,name,kind,brand,category,target_cents,notes,archived,product_id,store,date,price_cents,quantity,unit,pack,promo,note,next_product_id,next_observation_id
```

| `type` | Columns used besides `type` |
|---|---|
| `product` | `id`, `name`, `kind`, `brand`, `category`, `target_cents`, `notes`, `archived` |
| `observation` | `id`, `product_id`, `store`, `date`, `price_cents`, `quantity`, `unit`, `pack`, `promo`, `note` |
| `item` | `product_id`, `quantity`, `unit` |
| `counters` | `next_product_id`, `next_observation_id` |

Unused cells must be empty. Use `true`/`false`, positive integer cents (blank
for no target), positive integer IDs and multipliers, decimal quantity text,
lowercase units and ISO dates. Include exactly one counters row, both values
greater than all corresponding IDs. Rows can be in any order. References must
resolve **within** the batch. Import retains the larger counters and validates
both the batch and the combined book before writing. An invalid row, duplicate
ID, duplicate shopping item or conflicting product name rejects the whole import.
Export preserves archived products, original quantity text, multiline notes,
all receipts, shopping items and counters, including gaps after removals.

The UTF-8 JSON database starts like this:

```json
{"version": 1, "next_product_id": 1, "next_observation_id": 1, "products": [], "observations": [], "shopping": []}
```

The three arrays use exactly the corresponding `product`, `observation` and
`item` fields without `type`. IDs, counters, pack multipliers and cents are
JSON integers, `archived` and `promo` are booleans and an absent target is
`null`. Other fields, including quantities and dates, are strings. Computed
prices aren't stored. Unknown versions, duplicate JSON keys, wrong fields or
types, invalid dates and broken references stop the command, even with `--force`.

**Report JSON** is separate from the file format. `--json` prints one object;
read reports include `as_of`. Computed unit prices in cents, normalized base
quantities and percentages are exact strings: a decimal when terminating,
otherwise a reduced ratio such as `"100/3"` cents. `basis` names the comparison
unit. Unknown values are `null`. Paid prices, targets and estimated monetary
totals are integer cents. Human output uses dollars, up to four decimal places
for unit prices and two for money totals and percentages. Rounding is half up;
totals round once after summing exact amounts, so rounded rows may differ by a cent.

## Limitations

- **Single writer, plaintext.** No locking, syncing, account or encryption.
  Keep backups. Database and export writes flush and `fsync` a temporary file
  beside the destination before atomic replacement. Symlink destinations are
  refused.
- Prices are only as good as what you log. One currency per book; no live
  offers, tax calculations, stock checks or guarantees that a coupon still
  applies. A historical low at a store may no longer be available.
- Exit codes: `0` success (including empty reports), `1` data, file or business
  error, `2` invalid command syntax. Run the focused suite with
  `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests.test_priceledger`.
