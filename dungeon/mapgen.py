"""Seeded rooms, corridors and cardinal pathfinding."""

from collections import deque
from dataclasses import dataclass
from random import Random


Point = tuple[int, int]
STEPS = {"w": (0, -1), "a": (-1, 0), "s": (0, 1), "d": (1, 0)}
MIN_WIDTH, MAX_WIDTH = 20, 160
MIN_HEIGHT, MAX_HEIGHT = 10, 80


def offset(point: Point, step: Point) -> Point:
    return point[0] + step[0], point[1] + step[1]


@dataclass(frozen=True)
class DungeonMap:
    rows: tuple[str, ...]
    start: Point
    stairs: Point

    @property
    def width(self) -> int:
        return len(self.rows[0])

    @property
    def height(self) -> int:
        return len(self.rows)

    def walkable(self, point: Point) -> bool:
        col, row = point
        return (0 <= col < self.width and 0 <= row < self.height
                and self.rows[row][col] == ".")

    def neighbors(self, point: Point):
        for step in STEPS.values():
            target = offset(point, step)
            if self.walkable(target):
                yield target

    def distances(self, origin: Point) -> dict[Point, int]:
        distances = {origin: 0}
        pending = deque([origin])
        while pending:
            current = pending.popleft()
            for target in self.neighbors(current):
                if target not in distances:
                    distances[target] = distances[current] + 1
                    pending.append(target)
        return distances


def validate_size(width: int, height: int):
    if not MIN_WIDTH <= width <= MAX_WIDTH or not MIN_HEIGHT <= height <= MAX_HEIGHT:
        raise ValueError(f"width must be {MIN_WIDTH}..{MAX_WIDTH} and "
                         f"height must be {MIN_HEIGHT}..{MAX_HEIGHT}")


def generate(width: int, height: int, seed: int, level: int = 1) -> DungeonMap:
    """Carve a room per cell, joining each to an earlier cell and sometimes two."""
    validate_size(width, height)
    rng = Random(seed if level == 1 else f"{seed}:floor:{level}")
    tiles = [["#"] * width for _ in range(height)]
    columns, bands = width // 10, height // 6
    centers = []

    def connect(first, second):
        if rng.randrange(2):
            first, second = second, first
        left, right = sorted((first[0], second[0]))
        top, bottom = sorted((first[1], second[1]))
        for col in range(left, right + 1):
            tiles[first[1]][col] = "."
        for row in range(top, bottom + 1):
            tiles[row][second[0]] = "."

    for band in range(bands):
        top = band * height // bands
        bottom = (band + 1) * height // bands
        for cell in range(columns):
            left = cell * width // columns
            right = (cell + 1) * width // columns
            room_width = rng.randint(4, right - left - 2)
            room_height = rng.randint(3, bottom - top - 2)
            start_col = rng.randint(left + 1, right - room_width - 1)
            start_row = rng.randint(top + 1, bottom - room_height - 1)
            for row in range(start_row, start_row + room_height):
                for col in range(start_col, start_col + room_width):
                    tiles[row][col] = "."
            center = start_col + room_width // 2, start_row + room_height // 2
            earlier = []
            if cell:
                earlier.append(centers[-1])
            if band:
                earlier.append(centers[-columns])
            if earlier:
                connect(center, earlier.pop(rng.randrange(len(earlier))))
            if earlier and rng.randrange(4) == 0:
                connect(center, earlier[0])
            centers.append(center)

    rows = tuple("".join(row) for row in tiles)
    start = rng.choice(centers)
    distances = DungeonMap(rows, start, start).distances(start)
    return DungeonMap(rows, start, max(centers, key=distances.get))
