"""Lantern light reveals walls but not the tiles behind them."""

from .mapgen import DungeonMap, Point


def line_of_sight(board: DungeonMap, start: Point, end: Point) -> bool:
    """Trace a ray between tile centers, blocking diagonals at closed corners."""
    col, row = start
    delta_col, delta_row = end[0] - col, end[1] - row
    step_col = 1 if delta_col > 0 else -1
    step_row = 1 if delta_row > 0 else -1
    across, down = abs(delta_col), abs(delta_row)
    next_col, next_row = down, across
    while (col, row) != end:
        if next_col == next_row:
            if not (board.walkable((col + step_col, row)) or
                    board.walkable((col, row + step_row))):
                return False
            col += step_col
            row += step_row
            next_col += 2 * down
            next_row += 2 * across
        elif next_col < next_row:
            col += step_col
            next_col += 2 * down
        else:
            row += step_row
            next_row += 2 * across
        if (col, row) != end and not board.walkable((col, row)):
            return False
    return True


def field_of_view(board: DungeonMap, origin: Point, radius: int = 8) -> set[Point]:
    center_col, center_row = origin
    return {
        (col, row)
        for row in range(max(0, center_row - radius), min(board.height, center_row + radius + 1))
        for col in range(max(0, center_col - radius), min(board.width, center_col + radius + 1))
        if (col - center_col) ** 2 + (row - center_row) ** 2 <= radius ** 2
        and line_of_sight(board, origin, (col, row))
    }
