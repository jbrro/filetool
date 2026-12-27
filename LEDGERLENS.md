# LedgerLens

LedgerLens is a local double-entry personal finance CLI. Run it from this
directory with Python 3.10 or newer. It uses only the standard library.
Run `python3 -m ledgerlens --help` to see the commands. To try every financial
report without entering data, jump to the [scripted demo](#scripted-demo-with-real-output).

## Try it

The shell examples use the same `demo` directory and `db` variable. Keep that
shell open while you try them. Without `--db`, the default is `./ledgerlens.json`.
For a permanent ledger, choose a private path you want to keep.

```sh
demo=$(mktemp -d "$PWD/.ledgerlens.XXXXXXXX")
db="$demo/ledger.json"
python3 -m ledgerlens --db "$db" init
python3 -m ledgerlens --db "$db" account add Assets:Checking --type asset
python3 -m ledgerlens --db "$db" account add Equity:Opening --type equity
python3 -m ledgerlens --db "$db" account add Expenses:Food --type expense
python3 -m ledgerlens --db "$db" account add Expenses:Home --type expense
python3 -m ledgerlens --db "$db" account list

python3 -m ledgerlens --db "$db" add --date 2024-02-01 \
  --from Equity:Opening --to Assets:Checking --amount 500 --memo 'Opening balance'
python3 -m ledgerlens --db "$db" add --date 2024-02-28 \
  --from Assets:Checking --to Expenses:Food --amount 12.50 --payee 'Corner Café'
python3 -m ledgerlens --db "$db" add --date 2024-02-29 --payee Market \
  --tag groceries --tag household --status pending \
  --posting Assets:Checking -42.75 \
  --posting Expenses:Food 35 --posting Expenses:Home 7.75

python3 -m ledgerlens --db "$db" list --account Expenses --tag groceries
python3 -m ledgerlens --db "$db" balance Assets
python3 -m ledgerlens --db "$db" balance Assets --status cleared
python3 -m ledgerlens --db "$db" register Assets:Checking --start 2024-02-28 --json
```

`Assets` has **444.75 USD** including pending activity, or **487.50 USD**
cleared. The register starts with the café purchase, but its running balance
includes the earlier opening entry.

## Accounts and postings

- `account add NAME --type TYPE` accepts `asset`, `liability`, `income`,
  `expense`, or `equity`. Names are case-sensitive. Use `:` between nonempty
  components and quote names containing spaces. You can create `Assets:Checking`
  without creating `Assets`. Every account used in a posting must exist.
- `account close NAME` stops new postings to that account without erasing its
  history or closing its children. `account list [--type TYPE]` hides closed
  accounts unless you pass `--all`.
- `add --from SOURCE --to DESTINATION --amount AMOUNT` takes a positive amount.
  It posts the negative amount to the source and the positive amount to the
  destination. For example, a paycheck goes from an income account to an asset
  account. Balances show signed postings, not sign-adjusted account values.
- For splits, repeat `--posting ACCOUNT AMOUNT [CURRENCY]` instead. The compact
  form `--posting Assets:Checking=-42.75:USD` also works. Use at least two
  nonzero postings. The sum must be zero **in each currency**; there is no
  automatic exchange-rate conversion.
- Use plain decimal amounts without separators or exponents. `--currency` sets
  the default currency for the transaction (default `USD`). Three-letter ASCII
  codes are normalized to uppercase. Amounts display at least two decimal
  places and retain any additional significant fractional digits.
- Both forms accept `--date YYYY-MM-DD` (default: local today), `--payee`,
  `--memo`, repeated `--tag`, and `--status cleared|pending` (default: `cleared`).

## Inspect and correct

```sh
python3 -m ledgerlens --db "$db" list --start 2024-02-01 --end 2024-02-29 --json
python3 -m ledgerlens --db "$db" balance --as-of 2024-02-28
python3 -m ledgerlens --db "$db" register Expenses --currency USD
```

- `list` sorts by date, retaining entry order on the same day. Combine
  `--account`, `--payee` (case-insensitive substring), `--tag` (exact),
  `--start`, `--end`, `--status`, and `--currency` to narrow results.
- `show ID` displays a transaction using the ID from `add` or `list`. To
  correct an entry, `void ID` and add its replacement. Voids remain available
  via `show` and `list --all` but never affect balances or registers.
- `balance [ACCOUNT] [--as-of DATE]` shows a named account or all registered
  accounts, including closed ones. `register ACCOUNT [--start DATE] [--end DATE]`
  nets matching postings per transaction and tracks each currency separately.
  All date boundaries are inclusive. `--from` and `--to` are aliases for
  `--start` and `--end` in `list` and `register`.
- All three reports include descendants by default, so a parent total already
  contains its children. Use `--no-children` for direct postings only. Reports
  include pending and cleared entries unless filtered with `--status`. Use
  `--currency CODE` to restrict a report to one currency.

## Files and scripting

`--db PATH` and `--json` work before or after the command. JSON uses decimal
strings, ISO dates and stable transaction IDs. Single-record commands return
the record itself. Collections use `accounts`, `transactions`, `balances`, or
`entries`. An account without matching activity has an empty currency map.
Exit codes are `0` for success, `1` for ledger or file errors, and `2` for
argument errors. Command errors go to stderr; per-row CSV errors appear in
the import result. Run `python3 -m ledgerlens add --help` for command-specific
help. Replace `TRANSACTION_ID` and `RULE_ID` in examples with IDs from `list`
and `rule list` respectively.

The ledger is an **unencrypted** UTF-8 JSON file with `schema_version: 2`.
Keep it private and backed up. `init` never resets an existing file. Writes
use a same-directory temporary file, `fsync`, and atomic publication. An invalid
or unsupported ledger is rejected during normal edits. If loading fails,
keep a copy of the damaged file and restore a known-good backup. Use one
writer at a time; there is no concurrent edit merging. Phase-1 files (version
`1`) load with empty rules, budgets, schedules and import hashes. The next save
or JSON export writes integer version `2`, including for older `2.0` files.

## Import CSV files

CSV imports require a header row. Column options accept case-insensitive header
names or zero-based column indexes. Both target and default category must be
registered accounts. Amounts are signed postings to the target account:
negative spending amounts debit the category account, while positive income
amounts credit it. `--invert` reverses that convention.

```sh
cat > "$demo/bank.csv" <<'CSV'
date,amount,description,memo
2024-03-01,-42.75,Corner Café,lunch
2024-03-02,-18.00,Home Store,cleaning supplies
CSV

python3 -m ledgerlens --db "$db" import "$demo/bank.csv" \
  --target-account Assets:Checking \
  --default-category-account Expenses:Food \
  --date-col date --amount-col amount --payee-col description --memo-col memo
python3 -m ledgerlens --db "$db" import "$demo/bank.csv" \
  --target-account Assets:Checking --default-category-account Expenses:Food \
  --payee-col description --dry-run --json
```

Use repeated `--date-format` options for non-ISO dates, for example
`--date-format '%m/%d/%Y'`. Use `--delimiter ';'` for semicolon-separated files,
`--currency EUR` for a single currency (default USD), or `--currency-col NAME`
to require a currency on each row. Repeat `--tag` to tag the whole batch.
`--dry-run` previews without writing. By default, valid rows are saved even if
other rows fail. Invalid rows report their CSV row number and give exit code 1.
`--all-or-nothing` writes nothing on any row error; `imported` then counts
valid candidates, not committed rows.

Import rules match payees with regular expressions. Rules are evaluated in
insertion order; the first match changes the category account and appends its
tags. Add rules **before** importing; they don't recategorize existing entries.

```sh
python3 -m ledgerlens --db "$db" rule add '^Corner Café$' Expenses:Food --tag dining
python3 -m ledgerlens --db "$db" rule add 'Home Store' Expenses:Home --tag household
python3 -m ledgerlens --db "$db" rule list --json
python3 -m ledgerlens --db "$db" rule remove RULE_ID
```

## Budgets

`budget set` creates or replaces a limit for an expense account, month and
currency (`--currency`, default USD). Actuals include descendants. To roll
remaining amounts forward, set `--carryover` on both the source and receiving
months. A configured month without it resets the chain. Overspending can
leave a negative carryover.

```sh
python3 -m ledgerlens --db "$db" budget set Expenses:Food 250 \
  --month 2024-03 --carryover
python3 -m ledgerlens --db "$db" budget list --month 2024-03
python3 -m ledgerlens --db "$db" budget report --month 2024-03 --json
```

Budget reports include the configured budget, carryover, actual expense
postings, remaining amount, percentage used, and an `over_budget` flag.

## Recurring transactions

Recurring entries generate balanced transfers on weekly, monthly, or yearly
schedules. Monthly and yearly schedules preserve month-end anchoring: a start
date of January 31 generates February 29 in a leap year and the last day of
each subsequent month. `--end DATE` is inclusive; `--count N` limits the
number of occurrences. Omitting both leaves the schedule open. As with `add`,
you can set `--currency`, `--status`, `--payee`, `--memo` and repeated `--tag`.

```sh
python3 -m ledgerlens --db "$db" recurring add \
  --start 2024-03-31 --schedule monthly \
  --from Assets:Checking --to Expenses:Home --amount 120 \
  --payee 'Rent' --count 12
python3 -m ledgerlens --db "$db" recurring upcoming --until 2024-06-30
python3 -m ledgerlens --db "$db" recurring generate --until 2024-06-30
python3 -m ledgerlens --db "$db" recurring generate --until 2024-06-30
```

`upcoming` previews ungenerated dates through `--until`. Generated transactions
carry `recurring` and `recurring:ID` tags. Generation records each
occurrence and is idempotent, so rerunning the same command does not create
duplicates. `recurring list` shows schedule IDs; `recurring remove ID` removes
the schedule, not the history it generated.

## Phase 3 reports

Financial reports are grouped by currency. LedgerLens never adds USD to EUR or
uses an exchange rate implicitly; use `--currency CODE` when a single-currency
view is desired. Reports include pending and cleared entries but exclude voids.
Dates are inclusive. For range reports, omitted bounds use the earliest and
latest non-voided entries (today on an empty ledger). `balance-sheet` defaults
to all history. Decimal JSON fields are strings.

```sh
python3 -m ledgerlens --db "$db" report income-statement \
  --from 2024-01-01 --to 2024-03-31
python3 -m ledgerlens --db "$db" report balance-sheet --as-of 2024-03-31
python3 -m ledgerlens --db "$db" report cashflow --months 3 --as-of 2024-03-31
python3 -m ledgerlens --db "$db" report spending --month 2024-03
python3 -m ledgerlens --db "$db" report top-payees --limit 10 \
  --from 2024-01-01 --to 2024-03-31
python3 -m ledgerlens --db "$db" report tags \
  --from 2024-01-01 --to 2024-03-31 --json
```

- `income-statement` reverses the sign of income credits, then subtracts net
  expenses to give net income. Refunds reduce expenses.
- `balance-sheet` reports signed totals for asset, liability, equity, income,
  and expense accounts. `net_worth` is assets plus liabilities because a
  liability credit is stored as a negative signed balance.
- `cashflow --months N` (1–120) returns one row per month and currency with
  `in`, `out`, and `net` asset movement. The last month ends at `--as-of`
  (default: latest entry). Pure asset-to-asset transfers are excluded.
- `spending --month YYYY-MM` nets expenses by category, including refunds.
  Positive amounts get an ASCII `#` bar scaled to a maximum of 30 characters
  per currency; zero or negative totals have no bar.
- `top-payees` ranks expense postings by payee, independently for each currency.
  `--limit` defaults to 10. An empty payee is shown as `(no payee)`.
- `tags` (also `tags totals`) sums expenses for every tag on a transaction. A
  transaction with two tags contributes to both tag totals.

All six reports support `--json`. Cashflow returns `rows`; the others group
results under `currencies`, keyed by currency code. Empty ledgers default to
zero-valued USD groups and empty category, payee and tag lists. Unicode is
preserved in text and JSON. Aliases are `income`, `cash-flow`, `top_payees`,
`tag-totals` and `tags-totals`.

## Reconciliation

Use `list --status pending` to find a transaction ID. Check the statement
first, clear a matching entry, then reconcile again. Clearing is idempotent,
preserves transaction details, and refuses voided entries.

```sh
python3 -m ledgerlens --db "$db" reconcile Assets:Checking \
  --statement-balance 1200.00 --as-of 2024-03-31
python3 -m ledgerlens --db "$db" clear TRANSACTION_ID
python3 -m ledgerlens --db "$db" reconcile Assets:Checking \
  --statement-balance 1200.00 --as-of 2024-03-31 --json
```

Reconciliation reports the selected currency's cleared balance, statement
balance, `difference` (`statement_balance - cleared_balance`), and each pending
transaction affecting the account through the inclusive `--as-of` date. Account
names include descendants by default; add `--no-children` to reconcile only
direct postings. Use `--currency` for a non-USD account. Reconciliation is
read-only: a nonzero difference is a result, not an error or an adjustment.

## Forecasting

`forecast --months N` projects 1–12 months, starting the month after `--as-of`
(default: the latest non-voided entry, or today if empty). Each row starts at
the account's direct balance through that date, or the previous projection.
It adds the average monthly asset movement over `--trailing-months` (1–60,
default 3) plus the scheduled net for the projected month.

```sh
python3 -m ledgerlens --db "$db" forecast --months 6 --as-of 2024-03-31
python3 -m ledgerlens --db "$db" forecast --months 3 \
  --trailing-months 6 --currency USD --json
```

The text table and JSON rows contain the starting balance, trailing average,
recurring net, and projected balance for each asset account and currency.
Negative projected balances are retained for diagnosis and produce `WARNING`
lines in text plus `negative: true` rows and a `warnings` list in JSON.
The average uses calendar months **before** the as-of month, including zeros
for inactive months. Pure asset transfers don't affect that average. Opening
balances and previously generated recurring postings do, so a one-off deposit
or repeated costs can skew the projection. This is a heuristic, not a promise.
Forecasting doesn't write entries or mark occurrences generated.

## Exporting

JSON export is a full-fidelity snapshot: accounts, transactions including
voids, rules, budgets, recurring schedules, generated dates, and import hashes
are all retained. To restore, use the exported file directly as `--db`;
`import` is for CSV, not snapshots. Work on a copy to keep a backup pristine.

```sh
python3 -m ledgerlens --db "$db" export json "$demo/full.json"
python3 -m ledgerlens --db "$demo/full.json" balance Assets:Checking
```

CSV writes `date,amount,payee,memo,currency` for each nonzero movement, netted
per non-voided transaction and currency across the account and descendants.
`--currency CODE` restricts the export. `--account` defaults to the first asset
alphabetically (otherwise the first account). Both formats require `--force`
to replace an existing file and refuse the source ledger or a symlink as the
destination.

```sh
python3 -m ledgerlens --db "$db" export csv "$demo/checking.csv" \
  --account Assets:Checking
python3 -m ledgerlens --db "$db" import "$demo/checking.csv" \
  --target-account Assets:Checking \
  --default-category-account Expenses:Food --currency-col currency
```

The second command checks for duplicates in the same ledger. For a fresh
ledger, initialize it and add the target and category accounts first. Legacy
imports hash date, amount, payee and memo. With `--currency-col currency`,
duplicate checks compare those fields **and** currency against the target's
net movements and earlier rows in the file. Repeated identical rows collapse
to one. CSV doesn't restore splits, categories, tags, status, IDs, voids or
configuration. Use JSON for a lossless round trip.

## Sample ledger

`sample PATH` creates a standalone database at the positional path, not at
`--db`. It contains 12 accounts, 23 transactions, 12 budgets, two recurring
schedules and two import rules. **`--force` replaces the whole target file**;
don't point it at a real ledger. Sample and export writes are atomic.

```sh
python3 -m ledgerlens sample "$demo/sample.json"
python3 -m ledgerlens sample "$demo/sample.json"  # refuses overwrite
python3 -m ledgerlens sample "$demo/sample.json" --force
```

The sample uses January through March 2024 so every report can be replayed
without depending on today's date. Recurring IDs are `rent-plan` and
`utilities-plan`; transaction and rule IDs vary per run. When finished with
the manual examples, remove the temporary directory printed by `echo "$demo"`
after checking its contents.

## Scripted demo with real output

Run this independent block from the workspace root. It invokes the real CLI,
checks the JSON snapshot byte for byte, imports CSV into an empty ledger,
repeats the import, and runs the March budget on the restored snapshot.
`TemporaryDirectory` removes the workspace-local files even on failure.

```sh
PYTHONDONTWRITEBYTECODE=1 python3 - <<'PY'
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

with TemporaryDirectory(dir=Path.cwd()) as folder:
    def run(*args, db="sample.json"):
        subprocess.run([sys.executable, "-m", "ledgerlens", "--db", db, *args],
                       cwd=folder, env={**os.environ, "PYTHONPATH": str(Path.cwd())}, check=True)

    run("sample", "sample.json")
    run("report", "income-statement", "--from", "2024-01-01", "--to", "2024-03-31")
    run("report", "balance-sheet", "--as-of", "2024-03-31")
    run("report", "cashflow", "--months", "3", "--as-of", "2024-03-31")
    run("report", "spending", "--month", "2024-03")
    run("report", "top-payees", "--limit", "3")
    run("report", "tags")
    run("forecast", "--months", "2", "--as-of", "2024-03-31", "--trailing-months", "2")
    run("export", "csv", "checking.csv", "--account", "Assets:Checking")
    run("export", "json", "full.json")
    assert Path(folder, "sample.json").read_bytes() == Path(folder, "full.json").read_bytes()

    run("init", db="bank.json")
    run("account", "add", "Assets:Checking", "--type", "asset", db="bank.json")
    run("account", "add", "Expenses:Import", "--type", "expense", db="bank.json")
    import_args = ("import", "checking.csv", "Assets:Checking", "Expenses:Import", "--currency-col", "currency")
    run(*import_args, db="bank.json")
    run(*import_args, "--json", db="bank.json")
    run("balance", "Assets:Checking", db="bank.json")
    run("import", "checking.csv", "Assets:Checking", "Expenses:Food", "--currency-col", "currency", db="full.json")
    run("budget", "report", "--month", "2024-03", db="full.json")
PY
```

Complete stdout from this script:

```text
Created sample ledger at sample.json (23 transactions)
Income statement 2024-01-01 to 2024-03-31
USD  income 13750.00  expenses 5296.25  net 8453.75
Balance sheet as of 2024-03-31
USD  asset 13502.25  liability -48.50  equity -5000.00  income -13750.00  expense 5296.25  net worth 13453.75
Cash flow 2024-01 to 2024-03
month       currency  in          out         net
2024-01       USD     9850.00     1679.25     8170.75
2024-02       USD     4600.00     1746.40     2853.60
2024-03       USD     4300.00     1822.10     2477.90
Spending for 2024-03
USD total 1745.60
  Expenses:Housing     1450.00  ##############################
  Expenses:Utilities      145.00  ###
  Expenses:Food      102.10  ##
  Expenses:Transport       48.50  #
Top payees 2024-01-01 to 2024-03-25
USD  Home Rent  4350.00  (3)
USD  City Utilities  435.00  (3)
USD  Market Basket  198.50  (2)
Tags 2024-01-01 to 2024-03-25
USD  #recurring  4785.00  (6)
USD  #housing  4350.00  (3)
USD  #recurring:rent-plan  4350.00  (3)
USD  #recurring:utilities-plan  435.00  (3)
USD  #utilities  435.00  (3)
USD  #food  282.75  (3)
USD  #shopping  125.00  (1)
USD  #dining  84.25  (1)
USD  #fun  55.00  (1)
USD  #transport  48.50  (1)
Forecast as of 2024-03-31 for 2 month(s)
month       account                 currency  starting       average       recurring     projected
2024-04  Assets:Checking              USD      12002.25      5512.175      -1595.00     15919.425
2024-04  Assets:Savings               USD       1500.00          0.00          0.00       1500.00
2024-05  Assets:Checking              USD     15919.425      5512.175      -1595.00      19836.60
2024-05  Assets:Savings               USD       1500.00          0.00          0.00       1500.00
Exported 20 CSV row(s) to checking.csv
Exported 23 transaction(s) to full.json
Initialized bank.json
Assets:Checking  asset  open
Expenses:Import  expense  open
imported 20, skipped 0
{
  "imported": 0,
  "skipped": 20,
  "errors": [],
  "transactions": [],
  "dry_run": false
}
Assets:Checking  12002.25 USD
imported 0, skipped 20
Expenses:Entertainment  budget 120.00 USD  actual 0.00  remaining 120.00  0.00%
Expenses:Food  budget 803.60 USD  actual 102.10  remaining 701.50  12.70532603285216525634644102%
Expenses:Housing  budget 1500.00 USD  actual 1450.00  remaining 50.00  96.66666666666666666666666667%
Expenses:Transport  budget 180.00 USD  actual 48.50  remaining 131.50  26.94444444444444444444444444%
```

The three purchases charged directly to `Liabilities:Card` don't move checking,
so only **20 of 23** transactions appear in the CSV. The checking balance is
preserved, but the blank bank ledger has no budgets. The JSON copy keeps all
23 transactions and the budget configuration; reimporting checking adds none.
