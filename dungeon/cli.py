"""Command-line entry point and line-oriented terminal play."""

import argparse
import json
import random
import sys

from .bot import run_demo
from .game import DEFAULT_HEIGHT, DEFAULT_WIDTH, Game
from .mapgen import MAX_HEIGHT, MAX_WIDTH, MIN_HEIGHT, MIN_WIDTH
from .render import screen
from .storage import load_game, save_game


HELP = """W/A/S/D + Enter: move up/left/down/right. Bump a goblin to attack.
@ you   g goblin   ! potion   / blade   > stairs   # wall   . floor
Walk over loot to collect it. Beyond your light: % wall, , floor.
P drink potion   . wait   > descend   ? help   Q quit"""
PROMPT = "[WASD] move/attack  [P] drink  [.] wait  [>] down  [?] help  [Q] quit: "


def parser() -> argparse.ArgumentParser:
    options = argparse.ArgumentParser(prog="python3 -m dungeon", description="Lantern Depths")
    options.add_argument("--seed", type=int, help="integer seed (default: random)")
    options.add_argument("--width", type=int,
                         help=f"map columns, {MIN_WIDTH}..{MAX_WIDTH} (default: {DEFAULT_WIDTH})")
    options.add_argument("--height", type=int,
                         help=f"map rows, {MIN_HEIGHT}..{MAX_HEIGHT} (default: {DEFAULT_HEIGHT})")
    options.add_argument("--save", metavar="PATH", help="write a JSON snapshot on exit")
    options.add_argument("--load", metavar="PATH", help="resume a JSON snapshot")
    options.add_argument("--demo", type=int, metavar="N",
                         help="run N bot turns without a terminal and print JSON")
    return options


def interact(game: Game):
    terminal = sys.stdout.isatty() and sys.stdin.isatty()
    show_help = False
    while True:
        if terminal:
            print("\033[2J\033[H", end="")
        print(screen(game))
        if not game.player.alive:
            return
        if show_help:
            print(HELP)
        try:
            command = input(PROMPT if terminal else "").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if command in ("q", "quit"):
            return
        show_help = command == "?"
        if not show_help:
            game.act(command)


def main(argv=None) -> int:
    options = parser()
    args = options.parse_args(argv)
    if args.demo is not None and args.demo < 0:
        options.error("--demo must be non-negative")
    if args.load is not None:
        if any(value is not None for value in (args.seed, args.width, args.height)):
            options.error("--load cannot be combined with --seed, --width or --height")
        try:
            game = load_game(args.load)
        except (OSError, ValueError) as error:
            print(f"dungeon: cannot load {args.load}: {error}", file=sys.stderr)
            return 1
    else:
        seed = args.seed if args.seed is not None else random.randrange(2**32)
        width = args.width if args.width is not None else DEFAULT_WIDTH
        height = args.height if args.height is not None else DEFAULT_HEIGHT
        try:
            game = Game.new(seed, width, height)
        except ValueError as error:
            options.error(str(error))

    if args.demo is None:
        interact(game)
    else:
        game, restarts = run_demo(game, args.demo)

    if args.save is not None:
        try:
            save_game(game, args.save)
        except OSError as error:
            print(f"dungeon: cannot save {args.save}: {error}", file=sys.stderr)
            return 1
        if args.demo is None:
            print(f"Saved to {args.save}.")

    if args.demo is not None:
        print(json.dumps({
            "played": args.demo, "restarts": restarts, "seed": game.seed,
            "turns": game.turns, "level": game.level, "kills": game.kills,
            "hp": game.player.hp, "max_hp": game.player.max_hp,
            "alive": game.player.alive, "potions": game.player.potions,
            "attack": game.player.attack,
        }, sort_keys=True))
    return 0
