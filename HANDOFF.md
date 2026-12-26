# Lantern Depths Handoff

## Goal + Acceptance

Build an independent, playable Python terminal roguelike in `dungeon/` using
only the standard library. Acceptance includes seeded connected rooms and
corridors, tactical turns, line of sight and fog, potions and weapons, harder
floors, JSON saves, ASCII output and a headless N-turn demo. Verify the game,
run all documentation examples and keep the existing projects working.

## Completed Changes

- `dungeon/mapgen.py` builds connected floors and computes walking distances.
  `dungeon/sight.py` traces lantern rays and blocks closed corners.
- `dungeon/game.py` handles players, goblins, movement, combat, pickups,
  healing, stair transitions, difficulty and exploration memory.
- `dungeon/render.py`, `dungeon/cli.py`, `dungeon/__init__.py` and
  `dungeon/__main__.py` provide ASCII play via `python3 -m dungeon` with
  `--seed`, `--width`, `--height`, `--save`, `--load` and `--demo N`.
- `dungeon/bot.py` drives the ordinary turn engine. `dungeon/storage.py`
  validates and restores versioned JSON snapshots and saves by replacement.
- Added `tests/test_dungeon.py` and `DUNGEON.md`. The prior `loglens/` and
  `filetool/` packages, their docs and their tests remain present and unchanged.

## Verification + Real Results

- `python3 -m unittest -v tests.test_dungeon` — **24 tests in 0.708s; OK**.
- `python3 -m unittest discover -v` — **58 tests in 1.019s; OK**, including
  all 34 prior tests.
- Ran all eight commands in `DUNGEON.md`. Interactive play saved at turn 3,
  resumed at turn 3 and saved again at turn 4. Both example saves were removed.
- `python3 -m dungeon --seed 42 --demo 250` — alive on floor 3, 31/34 HP,
  attack 9, 13 kills and zero restarts. Saving at 150 and loading for 100
  more turns produced the same full game state as uninterrupted play.
- Flood fill reached every floor tile and the stairs on 24 maps. Additional
  placement checks passed on 300 minimum-size floors. Split-run replay matched
  uninterrupted play for 1,000 turns each at 20x10 and 60x18 and 80 at 160x80.

## Unfinished / Next

No required work remains. Play is endless and line-oriented. Optional future
work could add more enemy types or a bot limited to explored terrain.

## Constraints / Lessons

- Verified with Python 3.12.3. Work and temporary files stayed in this workspace;
  no dependencies, network calls or secrets were needed.
- Separate seeded generators for terrain and contents make later floors
  reproducible without saving an interpreter-specific random state.
- `--load` alone does not write. Specify `--save` to persist progress on
  exit, including death. Demo mode knows the map and restarts with the next
  seed if death leaves turns to play. `played` counts requested actions;
  `turns` is the final character's cumulative turn count.
