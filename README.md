# filetool

A small collection of local-first command-line tools and one terminal game,
written in Python 3.10+ using only the standard library. Nothing to install,
nothing phones home: clone the repo and run any tool from its root directory.

| Tool | What it does | Run it | Guide |
|---|---|---|---|
| **filetool** | Preview batch renames, quarantine duplicate files, undo either | `python3 -m filetool --help` | below |
| **loglens** | Parse app and web-server logs; statistics and reports, malformed lines tolerated | `python3 -m loglens --help` | [LOGLENS.md](LOGLENS.md) |
| **notevault** | Index and search a folder of Markdown notes, with backlinks and dated todos | `python3 -m notevault --help` | [NOTEVAULT.md](NOTEVAULT.md) |
| **csvlens** | Inspect CSV/TSV: type inference, typed filters, stats, table/JSON/CSV output | `python3 -m csvlens --help` | [CSVLENS.md](CSVLENS.md) |
| **snapvault** | Incremental local snapshots with SHA-256 dedupe, safe restore and verify | `python3 -m snapvault --help` | [SNAPVAULT.md](SNAPVAULT.md) |
| **subwatch** | Track subscriptions and free trials locally so renewals don't surprise you | `python3 -m subwatch --help` | [SUBWATCH.md](SUBWATCH.md) |
| **ledgerlens** | Local double-entry ledger: budgets, recurring schedules, reports, forecast, CSV/JSON round trips | `python3 -m ledgerlens --help` | [LEDGERLENS.md](LEDGERLENS.md) |
| **ironlog** | Local workout log: sets/reps/weight, PRs and estimated 1RM, weekly volume, CSV import/export | `python3 -m ironlog --help` | [IRONLOG.md](IRONLOG.md) |
| **shelflife** | Track pantry, fridge and freezer stock, expiry dates, shopping needs and food waste | `python3 -m shelflife --help` | [SHELFLIFE.md](SHELFLIFE.md) |
| **dungeon** | Lantern Depths: a seeded terminal roguelike with saves; no last floor | `python3 -m dungeon --help` | [DUNGEON.md](DUNGEON.md) |
| **streakline** | Track habits, daily reminders, weekly goals, streaks and calendars with lossless CSV import/export | `python3 -m streakline --help` | [STREAKLINE.md](STREAKLINE.md) |
| **recalldeck** | Review local flashcards with spaced repetition, due forecasts, retention stats and lossless CSV import/export | `python3 -m recalldeck --help` | [RECALLDECK.md](RECALLDECK.md) |
| **leafledger** | Track houseplant care schedules, overdue tasks, upcoming reminders and care history offline | `python3 -m leafledger --help` | [LEAFLEDGER.md](LEAFLEDGER.md) |
| **giftstash** | Capture gift ideas, plan occasions and buy-by dates, track budgets and flag repeat gifts offline | `python3 -m giftstash --help` | [GIFTSTASH.md](GIFTSTASH.md) |
| **pawledger** | Log pet medication doses, flag possible double doses and refills, and track care, vet visits and weight offline | `python3 -m pawledger --help` | [PAWLEDGER.md](PAWLEDGER.md) |
| **priceledger** | Compare grocery unit prices, spot shrinkflation and estimate a shopping list from local price history | `python3 -m priceledger --help` | [PRICELEDGER.md](PRICELEDGER.md) |

Run the whole test suite (870 tests) with:

```sh
python3 -m unittest discover -v
```

## filetool in detail

Preview batch renames, find duplicate files, and undo changes locally. Requires
Python 3.10+ and only the standard library. Run from this project directory;
`python -m filetool` works if `python` points to Python 3.10+.

```sh
python3 -m filetool --help
python3 -m filetool undo --help
python3 demo.py
python3 -m unittest discover -v
```

The demo creates three sample files in a temporary directory under the current
directory, runs the CLI, verifies both undos, and cleans up its own sample tree.

**Preview first.** Every operation, including undo, is read-only by default.
`--dry-run` makes this explicit. Repeat a command with `--apply` to write changes.
Each invocation rescans the directory; a preview is not a saved plan. The examples
use a directory called `My Files`; substitute your own data directory.

## Rename

```sh
python3 -m filetool 'My Files' --ext jpg --lower --prefix trip- --suffix=-edited
python3 -m filetool 'My Files' --ext jpg --lower --prefix trip- --suffix=-edited --apply
python3 -m filetool 'My Files' -r --ext txt --replace '^(Notes) (\d+)$' 'note-\2' --upper
python3 -m filetool 'My Files' --number --start 7 --pad 4 --dry-run
```

`Beach.JPG` becomes `trip-beach-edited.JPG` in the first example. Use `=` for
values starting with a dash. Rules run in this order, regardless of flag order:

1. `--replace REGEX TEXT` substitutes all matches in the stem using Python `re.sub`.
2. `--lower` or `--upper` changes the stem's case.
3. `--prefix` and `--suffix` add literal text around the result.
4. `--number` appends `_001`, `_002`, etc. `--start` defaults to 1 and can be 0;
   `--pad` is a minimum width from 1 to 100 (default 3).

The last extension is preserved exactly. The scan sorts by relative path, using
one sequence across directories. Existing destinations and repeated targets are
reported as `SKIP (collision)`; skipped files still consume their sequence number.
Names that would move files to a different directory are rejected.

## Find and quarantine duplicates

```sh
python3 -m filetool 'My Files' --dedupe -r
python3 -m filetool 'My Files' --dedupe -r --keep oldest --apply
python3 -m filetool 'My Files' --dedupe --keep newest --hidden --ext jpg --ext png
```

Only files with matching sizes are hashed, in 1 MiB chunks, using SHA-256. Each
group lists one `KEEP` and the other paths as `REMOVE`. The default `--keep
shortest` chooses the shortest relative path in characters. `oldest` and `newest`
use modification time. Ties use lexicographic path order.

`--apply` moves extras to `.filetool/quarantine/<ID>/` under the selected directory,
preserving their relative paths. **Nothing is permanently deleted.** Quarantine
does not reclaim disk space. The ID shown in a preview is illustrative; use the
actual apply log's ID for undo. Rename rules and `--dedupe` cannot be combined.

For both commands, `-r` / `--recursive` includes subdirectories, `--hidden`
includes dotfiles and dot-directories, and repeatable `--ext` filters by the last
extension, case-insensitively, with or without a dot. By default, only visible
regular files in the top directory are selected. Links and `.filetool` storage
are excluded even with `--hidden`.

## Undo

```sh
python3 -m filetool undo 'My Files'
python3 -m filetool undo 'My Files' --apply
python3 -m filetool undo 'My Files' --id 1798308043535189432 --apply
```

Undo selects the most recent outstanding nonempty rename or deduplication. To
select a particular operation, replace the example ID with the numeric filename
stem printed by that apply. Undo dependent operations most recent first.

Each apply, including undo and empty plans, writes `.filetool/logs/<ID>.json`
before moving files. A successful undo marks its original log with an `.undone`
file. Keep this storage intact. Undo validates relative paths, parent directories,
file identities, sizes, and modification times. A conflict or changed file stops
the undo rather than overwriting data. Empty quarantine directories may remain.

## Safety and limitations

- Work on a quiet directory with a backup. A batch is not an atomic transaction.
  If interrupted between moves, preview undo: entries still at their original
  locations are skipped. Resolve any reported conflicts before trying again.
- To avoid overwrites, each move creates a hard link at the destination before
  unlinking the source. The filesystem must support hard links, and source and
  destination must be on the same filesystem. A failure between these two steps
  can leave both names pointing to the data; inspect both before proceeding.
- Exit codes: `0` for success (including reported skips), `1` for file or rule
  errors, `2` for invalid command-line usage.
