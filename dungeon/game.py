"""The turn engine is independent of terminal input and output."""

from dataclasses import dataclass, field
from random import Random

from .mapgen import STEPS, DungeonMap, Point, generate, offset
from .sight import field_of_view


DEFAULT_WIDTH, DEFAULT_HEIGHT = 60, 18
POTION_HEAL = 12


@dataclass
class Actor:
    pos: Point
    hp: int
    max_hp: int
    attack: int
    defense: int

    @property
    def alive(self) -> bool:
        return self.hp > 0

    def strike(self, target: "Actor") -> int:
        damage = min(target.hp, max(1, self.attack - target.defense))
        target.hp -= damage
        return damage


@dataclass
class Player(Actor):
    potions: int = 1

    def heal(self, amount: int) -> int:
        restored = min(amount, self.max_hp - self.hp)
        self.hp += restored
        return restored


@dataclass
class Game:
    seed: int
    board: DungeonMap
    player: Player
    enemies: list[Actor] = field(default_factory=list)
    items: dict[Point, str] = field(default_factory=dict)
    level: int = 1
    turns: int = 0
    kills: int = 0
    seen: set[Point] = field(default_factory=set)
    visible: set[Point] = field(init=False)
    messages: list[str] = field(default_factory=list)

    def __post_init__(self):
        self.reveal()

    @classmethod
    def new(cls, seed: int, width: int = DEFAULT_WIDTH, height: int = DEFAULT_HEIGHT) -> "Game":
        board = generate(width, height, seed)
        game = cls(seed, board, Player(board.start, 30, 30, 5, 1))
        game.populate()
        game.note("Find the stairs (>) to descend.")
        return game

    def populate(self):
        distances = self.board.distances(self.board.start)
        spots = [pos for pos in distances if pos not in (self.board.start, self.board.stairs)]
        Random(f"{self.seed}:contents:{self.level}").shuffle(spots)
        weapon = min(spots[:4], key=distances.get)
        spots.remove(weapon)
        self.items = {weapon: "weapon", spots.pop(): "potion", spots.pop(): "potion"}
        count = min(18, max(2, len(distances) // 65) + (self.level - 1) // 2)
        health = 5 + 2 * self.level
        attack = 3 + (self.level - 1) // 2
        defense = (self.level - 1) // 3
        spawns = [pos for pos in spots if distances[pos] >= 6]
        self.enemies = [Actor(pos, health, health, attack, defense) for pos in spawns[:count]]

    def pickup(self):
        item = self.items.pop(self.player.pos, None)
        if item == "potion":
            self.player.potions += 1
            self.note("You collect a healing potion.")
        elif item == "weapon":
            self.player.attack = max(self.player.attack, 6 + self.level)
            self.note(f"You equip a blade. Attack: {self.player.attack}.")
        elif self.player.pos == self.board.stairs:
            self.note("Stairs down! Type > to descend.")

    def descend(self):
        self.level += 1
        self.board = generate(self.board.width, self.board.height, self.seed, self.level)
        self.player.pos = self.board.start
        self.player.max_hp += 2
        restored = self.player.heal(10)
        self.seen.clear()
        self.reveal()
        self.populate()
        self.note(f"Level {self.level}. You recover {restored} HP.")

    def reveal(self):
        self.visible = field_of_view(self.board, self.player.pos)
        self.seen.update(self.visible)

    def note(self, text: str):
        self.messages.append(text)
        self.messages = self.messages[-2:]

    def act(self, command: str) -> bool:
        """Return whether the action consumed a turn."""
        if not self.player.alive:
            return False
        self.messages.clear()
        if command in STEPS:
            target = offset(self.player.pos, STEPS[command])
            if not self.board.walkable(target):
                self.note("A wall blocks your way.")
                return False
            enemy = next((foe for foe in self.enemies if foe.pos == target), None)
            if enemy:
                damage = self.player.strike(enemy)
                if enemy.alive:
                    self.note(f"You hit a goblin for {damage}. It has {enemy.hp} HP.")
                else:
                    self.enemies.remove(enemy)
                    self.kills += 1
                    self.note("You slay a goblin.")
            else:
                self.player.pos = target
                self.pickup()
                self.reveal()
        elif command == "p":
            if not self.player.potions:
                self.note("You have no potions.")
                return False
            if self.player.hp == self.player.max_hp:
                self.note("You are already at full health.")
                return False
            self.player.potions -= 1
            restored = self.player.heal(POTION_HEAL)
            self.note(f"You drink a potion and recover {restored} HP.")
        elif command == ">":
            if self.player.pos != self.board.stairs:
                self.note("There are no stairs here.")
                return False
            self.descend()
        elif command == ".":
            self.note("You wait.")
        else:
            self.note("Unknown command. Type ? for help.")
            return False
        self.turns += 1
        if command != ">":
            self.enemy_turn()
        return True

    def enemy_turn(self):
        active = [enemy for enemy in self.enemies if enemy.pos in self.visible]
        if not active:
            return
        occupied = {enemy.pos for enemy in self.enemies}
        distances = self.board.distances(self.player.pos)
        damage = 0
        for enemy in active:
            if distances[enemy.pos] == 1:
                damage += enemy.strike(self.player)
                if not self.player.alive:
                    break
            else:
                for target in self.board.neighbors(enemy.pos):
                    if target not in occupied and distances[target] < distances[enemy.pos]:
                        occupied.remove(enemy.pos)
                        enemy.pos = target
                        occupied.add(target)
                        break
        if damage:
            self.note(f"You take {damage} damage.")
        if not self.player.alive:
            self.note("Your lantern goes dark. Game over.")
