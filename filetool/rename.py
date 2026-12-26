"""Filename transformations and deterministic rename planning."""

import re
from dataclasses import dataclass

from .files import Move


@dataclass(frozen=True)
class Rules:
    prefix: str = ""
    suffix: str = ""
    replace: tuple[str, str] | None = None
    case: str | None = None
    number: bool = False
    start: int = 1
    pad: int = 3

    def __post_init__(self):
        if self.start < 0 or not 1 <= self.pad <= 100:
            raise ValueError("--start must be nonnegative and --pad must be 1 to 100")
        if self.replace is not None:
            try:
                re.sub(*self.replace, "")
            except (re.error, IndexError, OverflowError) as error:
                raise ValueError(f"invalid --replace expression: {error}") from error

    def name_for(self, path, index):
        stem = path.stem
        if self.replace is not None:
            stem = re.sub(*self.replace, stem)
        if self.case == "lower":
            stem = stem.lower()
        elif self.case == "upper":
            stem = stem.upper()
        number = f"_{self.start + index:0{self.pad}d}" if self.number else ""
        name = f"{self.prefix}{stem}{self.suffix}{number}{path.suffix}"
        if name.casefold() in {"", ".", "..", ".filetool"} or any(char in name for char in "/\\\0"):
            raise ValueError(f"invalid output filename: {name!r}")
        return name


def plan_renames(paths, rules):
    moves = []
    skipped = []
    reserved = set()
    for index, source in enumerate(paths):
        target = source.with_name(rules.name_for(source, index))
        if target.name == source.name:
            continue
        move = Move(source, target)
        if target in reserved or target.is_symlink() or target.exists():
            skipped.append(move)
        else:
            moves.append(move)
            reserved.add(target)
    return moves, skipped
