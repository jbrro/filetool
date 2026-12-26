# Lantern Depths

Explore dark rooms, collect blades and potions, and see how deep you can get
before the goblins put out your lantern. There is no last floor. The game runs
in a text terminal with Python 3.10+ and the standard library. No installation
is needed. Run the examples from the directory containing `dungeon/`.

## Play and resume

```sh
python3 -m dungeon --help
python3 -m dungeon --seed 42 --width 60 --height 18 --save lantern.json
```

Type one command and press **Enter**. For a quick start on this seed, enter
`w`, `a`, `a` to move up and head left toward the corridor. Enter `q` to
save at turn 3. Resume and keep updating the same file with:

```sh
python3 -m dungeon --load lantern.json --save lantern.json
```

Entering `.` and then `q` now saves turn 4. To try a different route without
overwriting a checkpoint, omit `--save` or give it a different filename.

| Command | Effect |
| --- | --- |
| `w` `a` `s` `d` | Move up, left, down, right. Moving into a goblin attacks without stepping forward. |
| `p` | Drink one potion for up to 12 HP. You start with one. |
| `.` | Wait one turn. |
| `>` | Descend while standing on the stairs. The status line shows `[> here]`. |
| `?` | Show controls and the map key. |
| `q` | Quit. With `--save`, write the current game to disk. |

## Reading the map

- `@` is you, `g` a goblin, `>` the stairs, `#` a wall and `.` open ground.
- Walk onto `!` to collect a potion or `/` to equip a stronger blade. Your
  attack, potions and kill count carry over between floors.
- Your lantern reaches eight tiles. Walls block sight. Blank space is unknown;
  `%` and `,` are remembered walls and floors. Known stairs stay marked.
  Goblins and loot only appear in your current light.
- After you move, attack, wait or drink, visible goblins take one step toward
  you or attack if already beside you. Damage is attack minus defense, with a
  minimum of one. A slain goblin cannot retaliate. Invalid actions, walking
  into walls and asking for help cost no turns.
- Descending costs one turn, increases maximum HP by two and restores up to
  ten HP. The new floor starts without an enemy turn. Goblins gain health
  every floor and grow stronger and better armored as you go. At zero HP,
  `X` marks your last stand and interactive play ends.

## Options and saves

New games accept an integer `--seed` (random if omitted), `--width` from 20
to 160 and `--height` from 10 to 80. The default map is 60 by 18, plus status
and prompt lines. The header displays the seed. Use the same seed and size
to repeat a layout and its initial contents.

`--save PATH` writes a versioned JSON snapshot when play ends, including on
quit, end of input, death or demo completion. It replaces the destination
using a temporary file in the same directory. Choose a writable directory
and a filename you are willing to replace. Saving a dead character does not
revive it. `--load PATH` restores the terrain, exploration, actors, equipment,
items and counters. It cannot be combined with new-game seed or size options.

## Headless verification

```sh
python3 -m dungeon --seed 42 --demo 250
python3 -m dungeon --seed 42 --demo 150 --save lantern-demo.json
python3 -m dungeon --load lantern-demo.json --demo 100
```

The bot knows the map but uses the same actions and combat rules as the
player. `--demo N` takes a non-negative number of turns, reads no input and
prints one JSON object. Zero turns inspects the starting or loaded state.
If the hero dies with turns left, the bot starts a fresh run with the next
seed and the same dimensions. `played` counts turns in this invocation;
`restarts` counts new runs after death. `turns` and the remaining stats refer
to the final character, including any turns already in the save.

Verified on Python 3.12.3: seed 42 reached floor 2 at turn 150. Both the
uninterrupted run and the 100-turn continuation finished at turn 250 on
floor 3 with **31/34 HP, 13 kills and zero restarts**. The continuation
reported `played: 100` and left the checkpoint at turn 150.

## Tests

```sh
python3 -m unittest -v tests.test_dungeon
python3 -m unittest discover -v
```

The first command checks the game alone. Discovery includes the existing
`filetool` and `loglens` suites as well.
