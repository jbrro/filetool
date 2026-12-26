"""Plain ASCII views for the map and terminal interface."""

from .game import Game


def render(game: Game) -> str:
    """Return exactly one character per map tile, including unexplored space."""
    board = game.board
    tiles = [[" "] * board.width for _ in range(board.height)]
    for col, row in game.seen:
        terrain = board.rows[row][col]
        if (col, row) == board.stairs:
            tiles[row][col] = ">"
        elif (col, row) in game.visible:
            tiles[row][col] = terrain
        else:
            tiles[row][col] = "%" if terrain == "#" else ","
    for (col, row), kind in game.items.items():
        if (col, row) in game.visible:
            tiles[row][col] = "!" if kind == "potion" else "/"
    for enemy in game.enemies:
        if enemy.pos in game.visible:
            col, row = enemy.pos
            tiles[row][col] = "g"
    col, row = game.player.pos
    tiles[row][col] = "@" if game.player.alive else "X"
    return "\n".join("".join(line) for line in tiles)


def screen(game: Game) -> str:
    hero = game.player
    filled = (12 * hero.hp + hero.max_hp - 1) // hero.max_hp
    bar = "=" * filled + "-" * (12 - filled)
    title = (f"LANTERN DEPTHS | Floor {game.level} | Turn {game.turns} | "
             f"Kills {game.kills} | Seed {game.seed}")
    status = (f"HP [{bar}] {hero.hp}/{hero.max_hp}   ATK {hero.attack}   "
              f"DEF {hero.defense}   Potions: {hero.potions}")
    if hero.pos == game.board.stairs:
        status += "   [> here]"
    feedback = game.messages or ["g goblin   ! potion   / blade   > stairs down"]
    return "\n".join([title, status, render(game), *feedback])
