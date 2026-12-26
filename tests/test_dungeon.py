import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from dungeon.bot import run_demo
from dungeon.cli import main
from dungeon.game import Actor, Game, Player
from dungeon.mapgen import DungeonMap, generate
from dungeon.render import render, screen
from dungeon.sight import field_of_view, line_of_sight
from dungeon.storage import load_game, save_game


class MapTests(unittest.TestCase):
    def test_seed_reproduces_map(self):
        self.assertEqual(generate(60, 18, 42), generate(60, 18, 42))
        self.assertNotEqual(generate(60, 18, 42), generate(60, 18, 43))

    def test_all_floor_is_connected(self):
        for width, height in [(20, 10), (37, 17), (60, 18), (160, 80)]:
            for seed in range(6):
                with self.subTest(width=width, height=height, seed=seed):
                    board = generate(width, height, seed)
                    self.assertEqual((board.width, board.height), (width, height))
                    self.assertNotEqual(board.start, board.stairs)
                    floor = {(col, row) for row, line in enumerate(board.rows)
                             for col, tile in enumerate(line) if tile == "."}
                    reached = {board.start}
                    pending = [board.start]
                    while pending:
                        col, row = pending.pop()
                        for target in [(col + 1, row), (col - 1, row),
                                       (col, row + 1), (col, row - 1)]:
                            if target in floor and target not in reached:
                                reached.add(target)
                                pending.append(target)
                    self.assertIn(board.stairs, reached)
                    self.assertEqual(reached, floor)

    def test_invalid_dimensions(self):
        for width, height in [(19, 10), (20, 9), (161, 20), (30, 81)]:
            with self.assertRaises(ValueError):
                generate(width, height, 0)


def corridor():
    board = DungeonMap(("########", "#......#", "########"), (1, 1), (6, 1))
    return Game(7, board, Player(board.start, 12, 12, 5, 1))


class CombatTests(unittest.TestCase):
    def test_damage_minimum_defense_and_overkill(self):
        attacker = Actor((1, 1), 10, 10, 6, 100)
        target = Actor((2, 1), 5, 5, 3, 2)
        self.assertEqual(attacker.strike(target), 4)
        self.assertEqual(target.strike(attacker), 1)
        self.assertEqual(attacker.hp, 9)
        self.assertEqual(attacker.strike(target), 1)
        self.assertEqual(target.hp, 0)
        self.assertFalse(target.alive)

    def test_bump_retaliation_and_kill(self):
        game = corridor()
        foe = Actor((2, 1), 7, 7, 4, 1)
        game.enemies = [foe]
        self.assertTrue(game.act("d"))
        self.assertEqual((foe.hp, game.player.hp), (3, 9))
        self.assertTrue(game.act("d"))
        self.assertEqual(game.player.pos, (1, 1))
        self.assertEqual((game.turns, game.kills, game.player.hp), (2, 1, 9))
        self.assertEqual(game.enemies, [])
        game.act("d")
        self.assertEqual(game.player.pos, (2, 1))

    def test_walls_are_free_wait_is_not_and_death_ends_play(self):
        game = corridor()
        game.enemies = [Actor((3, 1), 2, 2, 20, 0), Actor((4, 1), 2, 2, 20, 0)]
        self.assertFalse(game.act("a"))
        self.assertFalse(game.act("?"))
        self.assertEqual(game.turns, 0)
        game.act(".")
        self.assertEqual([foe.pos for foe in game.enemies], [(2, 1), (3, 1)])
        self.assertEqual(game.player.hp, 12)
        game.act(".")
        self.assertFalse(game.player.alive)
        self.assertFalse(game.act("d"))
        self.assertEqual(game.turns, 2)


class SightTests(unittest.TestCase):
    def test_walls_and_closed_corners_block_sight(self):
        board = DungeonMap(("#####", "#.#.#", "##..#", "#####"), (1, 1), (3, 2))
        visible = field_of_view(board, board.start)
        self.assertIn((2, 1), visible)
        self.assertNotIn((3, 1), visible)
        self.assertNotIn((2, 2), visible)
        self.assertTrue(line_of_sight(board, (2, 2), (3, 1)))

    def test_unseen_enemies_do_not_chase(self):
        board = DungeonMap(("#####", "#.#.#", "#...#", "#####"), (1, 1), (3, 2))
        enemy = Actor((3, 1), 5, 5, 2, 0)
        game = Game(8, board, Player(board.start, 12, 12, 4, 0), [enemy])
        game.act(".")
        self.assertEqual(enemy.pos, (3, 1))
        game.act("s")
        game.act("d")
        self.assertEqual(enemy.pos, (3, 2))
        self.assertIn(board.start, game.seen)


class ProgressionTests(unittest.TestCase):
    def test_potion_restores_twelve_before_enemy_attack(self):
        game = corridor()
        game.player.max_hp = 30
        game.player.hp = 2
        game.enemies = [Actor((2, 1), 7, 7, 4, 0)]
        self.assertTrue(game.act("p"))
        self.assertEqual((game.player.hp, game.player.potions, game.turns), (11, 0, 1))

    def test_potion_pickup_and_heal_cap(self):
        game = corridor()
        game.items[(2, 1)] = "potion"
        game.act("d")
        self.assertEqual(game.player.potions, 2)
        self.assertNotIn((2, 1), game.items)
        self.assertFalse(game.act("p"))
        self.assertEqual(game.player.potions, 2)
        game.player.hp -= 3
        self.assertTrue(game.act("p"))
        self.assertEqual((game.player.hp, game.player.potions), (12, 1))
        game.player.potions = 0
        game.player.hp = 1
        self.assertFalse(game.act("p"))
        self.assertEqual(game.turns, 2)

    def test_weapon_improves_next_strike(self):
        game = corridor()
        game.items[(2, 1)] = "weapon"
        game.enemies = [Actor((4, 1), 7, 7, 3, 0)]
        game.act("d")
        self.assertEqual(game.player.attack, 7)
        self.assertFalse(game.items)
        game.act("d")
        self.assertEqual(game.kills, 1)

    def test_stairs_require_position_and_reset_floor_only(self):
        game = Game.new(17, 46, 16)
        old_floor = game.board
        old_health = game.enemies[0].max_hp
        self.assertFalse(game.act(">"))
        game.player.pos = game.board.stairs
        game.player.hp = 26
        game.player.attack = 7
        game.player.potions = 3
        game.kills = 2
        game.seen.update(game.board.distances(game.board.start))
        self.assertTrue(game.act(">"))
        self.assertEqual((game.level, game.turns, game.kills), (2, 1, 2))
        self.assertNotEqual(game.board, old_floor)
        self.assertEqual(game.board, generate(46, 16, 17, 2))
        self.assertEqual(game.player.pos, game.board.start)
        self.assertEqual((game.player.hp, game.player.max_hp), (32, 32))
        self.assertEqual((game.player.attack, game.player.potions), (7, 3))
        self.assertEqual(game.seen, game.visible)
        self.assertGreater(game.enemies[0].max_hp, old_health)
        self.assertCountEqual(game.items.values(), ["potion", "potion", "weapon"])
        spots = [game.player.pos, game.board.stairs, *game.items]
        spots.extend(enemy.pos for enemy in game.enemies)
        self.assertEqual(len(set(spots)), len(spots))


class RenderTests(unittest.TestCase):
    def test_stairs_indicator_outlasts_turn_messages(self):
        game = corridor()
        game.act("a")
        self.assertIn("wall blocks", screen(game))
        game.act("d")
        self.assertNotIn("wall blocks", screen(game))
        for _ in range(4):
            game.act("d")
        game.act(".")
        self.assertIn("[> here]", screen(game))

    def test_render_dimensions_and_fog(self):
        game = Game.new(27, 39, 15)
        image = render(game)
        self.assertTrue(image.isascii())
        self.assertEqual(len(image.splitlines()), 15)
        self.assertTrue(all(len(line) == 39 for line in image.splitlines()))
        self.assertEqual(image.count("@"), 1)
        self.assertIn(" ", image)
        self.assertNotIn(">", image)

    def test_fog_remembers_terrain_but_not_enemies_or_items(self):
        board = DungeonMap(("#" * 16, "#" + "." * 14 + "#", "#" * 16), (1, 1), (14, 1))
        game = Game(7, board, Player(board.start, 12, 12, 4, 0))
        game.enemies = [Actor((2, 1), 2, 2, 2, 0)]
        game.items = {(3, 1): "potion", (4, 1): "weapon"}
        self.assertIn("@g!/", render(game))
        game.player.pos = (13, 1)
        game.reveal()
        image = render(game)
        self.assertIn("@>", image)
        self.assertIn(",,,,", image)
        self.assertIn("%", image)
        self.assertFalse(set("g!/") & set(image))


class DemoTests(unittest.TestCase):
    def test_bot_survives_and_descends(self):
        game, restarts = run_demo(Game.new(42), 250)
        self.assertEqual((game.turns, restarts), (250, 0))
        self.assertTrue(game.player.alive)
        self.assertGreater(game.kills, 0)
        self.assertGreater(game.level, 1)

    def test_demo_after_death_restarts_at_next_seed(self):
        game = Game.new(123, 25, 10)
        game.player.hp = 0
        next_game, restarts = run_demo(game, 8)
        self.assertEqual((next_game.seed, next_game.turns, restarts), (124, 8, 1))
        self.assertEqual(next_game.board.width, 25)

    def test_cli_demo_is_headless_and_repeatable(self):
        results = []
        for _ in range(2):
            output = io.StringIO()
            with patch("builtins.input", side_effect=AssertionError), redirect_stdout(output):
                self.assertEqual(main(["--seed", "0", "--width", "37", "--height", "13",
                                       "--demo", "50"]), 0)
            results.append(json.loads(output.getvalue()))
        self.assertEqual(results[0], results[1])
        self.assertEqual(results[0]["played"], 50)
        self.assertTrue(results[0]["alive"])

    def test_interactive_help_wait_quit(self):
        output = io.StringIO()
        with patch("builtins.input", side_effect=["?", ".", "Q"]), redirect_stdout(output):
            self.assertEqual(main(["--seed", "1"]), 0)
        self.assertIn("Bump a goblin", output.getvalue())
        self.assertIn("Turn 1", output.getvalue())
        self.assertNotIn("Turn 2", output.getvalue())

    def test_cli_rejects_bad_dimensions_and_turns(self):
        for args in [["--width", "0"], ["--height", "99999"], ["--demo", "-1"],
                     ["--load", "save.json", "--seed", "0"]]:
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as caught:
                main(args)
            self.assertEqual(caught.exception.code, 2)


class SaveTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "my run.json"

    def test_round_trip_and_future_turns(self):
        game, _ = run_demo(Game.new(-123, 38, 13), 85)
        save_game(game, self.path)
        snapshot = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(snapshot["version"], 1)
        loaded = load_game(self.path)
        self.assertEqual(loaded, game)
        self.assertEqual(render(loaded), render(game))
        self.assertEqual(run_demo(loaded, 100), run_demo(game, 100))

    def test_demo_save_and_interactive_resume_to_same_file(self):
        path = str(self.path)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(["--seed", "0", "--demo", "30", "--save", path]), 0)
        expected = load_game(path)
        self.assertEqual(expected.turns, 30)
        expected.act(".")
        with patch("builtins.input", side_effect=[".", "q"]), redirect_stdout(io.StringIO()):
            self.assertEqual(main(["--load", path, "--save", path]), 0)
        self.assertEqual(load_game(path), expected)

    def test_malformed_saves_rejected_before_play(self):
        save_game(Game.new(27), self.path)
        valid = json.loads(self.path.read_text(encoding="utf-8"))
        for change in [{"version": 99}, {"items": {}}, {"seen": [[60, 0]]},
                       {"enemies": [valid["player"]]},
                       {"items": [[valid["player"]["pos"], "potion"]]}, {"level": False},
                       {"board": {**valid["board"], "stairs": [0, 0]}}, {"messages": ["\x1b[2J"]}]:
            with self.subTest(change=change):
                self.path.write_text(json.dumps({**valid, **change}), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "invalid dungeon save"):
                    load_game(self.path)

    def test_file_errors_reported_without_overwriting(self):
        self.path.write_text("not JSON", encoding="utf-8")
        path = str(self.path)
        with redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(main(["--load", path, "--save", path, "--demo", "0"]), 1)
            self.assertEqual(main(["--save", str(self.path.parent), "--demo", "0"]), 1)
        self.assertIn("cannot load", errors.getvalue())
        self.assertIn("cannot save", errors.getvalue())
        self.assertEqual(self.path.read_text(encoding="utf-8"), "not JSON")
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
