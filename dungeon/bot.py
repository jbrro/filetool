"""A deterministic, map-aware demo driver using the normal turn engine."""

from .game import POTION_HEAL, Game
from .mapgen import STEPS, offset


def choose_action(game: Game) -> str:
    hero = game.player
    if hero.pos == game.board.stairs:
        return ">"
    if hero.potions and hero.max_hp - hero.hp >= POTION_HEAL:
        return "p"

    adjacent = set(game.board.neighbors(hero.pos))
    threats = [foe for foe in game.enemies if foe.pos in adjacent]
    if threats:
        target = min(threats, key=lambda foe: foe.hp).pos
    else:
        distances = game.board.distances(hero.pos)
        goals = [pos for pos, kind in game.items.items()
                 if kind == "weapon" or not hero.potions]
        target = min(goals, key=distances.get, default=game.board.stairs)
        while target not in adjacent:
            target = min(game.board.neighbors(target), key=distances.get)
    return next(key for key, step in STEPS.items() if offset(hero.pos, step) == target)


def run_demo(game: Game, turns: int) -> tuple[Game, int]:
    """Play exactly turns actions. After a death, start the next seed if needed."""
    restarts = 0
    for _ in range(turns):
        if not game.player.alive:
            game = Game.new(game.seed + 1, game.board.width, game.board.height)
            restarts += 1
        if not game.act(choose_action(game)):
            raise RuntimeError("bot chose an invalid action")
    return game, restarts
