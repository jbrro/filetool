"""Versioned JSON snapshots. Future floors depend only on seed and depth."""

import json
from dataclasses import asdict
from pathlib import Path
from tempfile import NamedTemporaryFile

from .game import Actor, Game, Player
from .mapgen import DungeonMap, Point, validate_size


def save_game(game: Game, path: str | Path):
    path = Path(path)
    snapshot = {
        "version": 1, "seed": game.seed, "level": game.level,
        "turns": game.turns, "kills": game.kills, "board": asdict(game.board),
        "player": asdict(game.player), "enemies": [asdict(foe) for foe in game.enemies],
        "items": [[pos, kind] for pos, kind in game.items.items()],
        "seen": sorted(game.seen), "messages": game.messages,
    }
    temporary = NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False)
    try:
        with temporary:
            json.dump(snapshot, temporary, sort_keys=True)
            temporary.write("\n")
        Path(temporary.name).replace(path)
    finally:
        Path(temporary.name).unlink(missing_ok=True)


def _number(value, minimum=0) -> int:
    if type(value) is not int or (minimum is not None and value < minimum):
        raise ValueError("invalid integer")
    return value


def _point(value) -> Point:
    if not isinstance(value, list) or len(value) != 2:
        raise ValueError("invalid position")
    return _number(value[0]), _number(value[1])


def _board(data) -> DungeonMap:
    rows = data["rows"]
    if not isinstance(rows, list) or not rows or not all(isinstance(row, str) for row in rows):
        raise ValueError("missing terrain")
    board = DungeonMap(tuple(rows), _point(data["start"]), _point(data["stairs"]))
    validate_size(board.width, board.height)
    if any(len(row) != board.width or set(row) - {"#", "."} for row in rows):
        raise ValueError("invalid terrain")
    if not board.walkable(board.start) or board.start == board.stairs:
        raise ValueError("invalid starting position")
    reached = board.distances(board.start)
    if board.stairs not in reached or len(reached) != sum(row.count(".") for row in rows):
        raise ValueError("disconnected floor or missing stairs")
    return board


def _actor(data, player=False):
    pos = _point(data["pos"])
    health = _number(data["hp"], 0 if player else 1)
    maximum = _number(data["max_hp"], 1)
    if health > maximum:
        raise ValueError("health exceeds maximum")
    stats = pos, health, maximum, _number(data["attack"], 1), _number(data["defense"])
    if player:
        return Player(*stats, _number(data["potions"]))
    return Actor(*stats)


def _restore(data) -> Game:
    if _number(data["version"]) != 1:
        raise ValueError("unsupported version")
    for key in ("enemies", "items", "seen", "messages"):
        if not isinstance(data[key], list):
            raise ValueError(f"expected a list for {key}")
    board = _board(data["board"])
    player = _actor(data["player"], player=True)
    enemies = [_actor(foe) for foe in data["enemies"]]
    positions = {player.pos, *(foe.pos for foe in enemies)}
    if len(positions) != len(enemies) + 1 or not all(map(board.walkable, positions)):
        raise ValueError("invalid actor positions")
    items = {}
    for coords, kind in data["items"]:
        pos = _point(coords)
        if not board.walkable(pos) or pos in (player.pos, board.stairs) or pos in items:
            raise ValueError("invalid item position")
        if kind not in ("potion", "weapon"):
            raise ValueError("unknown item")
        items[pos] = kind
    seen = {_point(pos) for pos in data["seen"]}
    if any(col >= board.width or row >= board.height for col, row in seen):
        raise ValueError("exploration outside map")
    messages = data["messages"]
    if len(messages) > 2 or not all(isinstance(text, str) and text.isprintable()
                                    for text in messages):
        raise ValueError("invalid messages")
    return Game(seed=_number(data["seed"], None), board=board, player=player,
                enemies=enemies, items=items, level=_number(data["level"], 1),
                turns=_number(data["turns"]), kills=_number(data["kills"]),
                seen=seen, messages=messages)


def load_game(path: str | Path) -> Game:
    try:
        with Path(path).open(encoding="utf-8") as source:
            return _restore(json.load(source))
    except (KeyError, TypeError, ValueError, RecursionError) as error:
        raise ValueError(f"invalid dungeon save: {error}") from error
