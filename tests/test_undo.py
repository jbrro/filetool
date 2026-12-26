import json
from unittest.mock import patch

from filetool.files import move_file

from .support import FileToolCase


class UndoTests(FileToolCase):
    def test_undo_both_operations_in_reverse_order(self):
        names = ["Résumé 1.txt", "子 目录/同じ.txt"]
        for name in names:
            self.create(name)
        self.cli("-r", "--prefix", "★ ", "--apply")
        self.cli("-r", "--dedupe", "--apply")
        before = self.snapshot()
        self.assertIn("RESTORE", self.cli(undo=True))
        self.assertEqual(before, self.snapshot())
        self.cli("--apply", undo=True)
        self.assertTrue((self.root / "子 目录/★ 同じ.txt").is_file())
        self.cli("--apply", undo=True)
        for name in names:
            self.assertEqual((self.root / name).read_bytes(), b"sample")
        self.assertEqual([log["operation"] for log in self.logs().values()],
                         ["rename", "dedupe", "undo", "undo"])
        self.cli(undo=True, status=1)

    def test_explicit_id_and_empty_apply_log(self):
        self.create("first.txt")
        self.create("second.jpg")
        self.cli("--prefix", "old-", "--ext", "txt", "--apply")
        first_id, = self.logs()
        self.cli("--prefix", "new-", "--ext", "jpg", "--apply")
        self.cli("--ext", "png", "--dedupe", "--apply")
        self.assertEqual(len(self.logs()), 3)
        self.cli("--id", first_id, "--apply", undo=True)
        self.assertTrue((self.root / "first.txt").exists())
        self.assertTrue((self.root / "new-second.jpg").exists())
        self.cli("--id", first_id, undo=True, status=1)
        self.assertIn("new-second.jpg -> second.jpg", self.cli(undo=True))

    def test_conflict_aborts_entire_undo(self):
        self.create("a")
        self.create("b")
        self.cli("--prefix", "X", "--apply")
        self.create("a", b"new")
        before = self.snapshot()
        self.cli("--apply", undo=True, status=1)
        self.assertEqual(before, self.snapshot())

    def test_refuse_changed_file(self):
        self.create("a")
        self.cli("--upper", "--apply")
        self.create("A", b"edited content")
        self.assertIn("changed", self.cli("--apply", undo=True, status=1))
        self.assertEqual((self.root / "A").read_bytes(), b"edited content")

    def test_partial_apply_can_be_reversed(self):
        self.create("one")
        self.create("two")

        def interrupt(root, move, expected):
            if move.source.name == "two":
                raise OSError("interrupted")
            move_file(root, move, expected)

        with patch("filetool.history.move_file", interrupt):
            self.cli("--prefix", "X", "--apply", status=1)
        self.assertTrue((self.root / "Xone").exists())
        self.cli("--apply", undo=True)
        for name in ["one", "two"]:
            self.assertEqual((self.root / name).read_bytes(), b"sample")

    def test_log_with_unsafe_paths_is_rejected(self):
        self.create("safe")
        self.cli("--prefix", "X", "--apply")
        run_id, = self.logs()
        data = self.logs()[run_id]
        log = self.root / ".filetool/logs" / f"{run_id}.json"
        for unsafe in ["../sibling", str(self.base / "sibling"), ".filetool/logs/bad", "a/../safe"]:
            with self.subTest(path=unsafe):
                data["moves"][0]["source"] = unsafe
                log.write_text(json.dumps(data), encoding="utf-8")
                self.cli("--apply", undo=True, status=1)
                self.assertTrue((self.root / "Xsafe").exists())
                self.assertFalse((self.base / "sibling").exists())

    def test_invalid_id_and_malformed_log(self):
        self.create(".filetool/logs/101.json", b"{")
        self.cli("--id", "../101", undo=True, status=1)
        self.cli("--apply", undo=True, status=1)

    def test_symlinks_are_not_scanned_or_overwritten(self):
        sibling = self.base / "sibling"
        sibling.mkdir()
        (sibling / "other").write_bytes(b"outside")
        (self.root / "linked").symlink_to(sibling, target_is_directory=True)
        (self.root / "Xfile").symlink_to(sibling / "missing")
        (self.root / "ref").symlink_to(sibling / "other")
        self.create("file")
        output = self.cli("--prefix", "X", "--apply", "-r", "--hidden")
        self.assertIn("Renames: 0; skipped: 1", output)
        self.assertTrue((self.root / "Xfile").is_symlink())
        self.assertEqual((sibling / "other").read_bytes(), b"outside")

    def test_reserved_storage_must_not_be_a_symlink(self):
        sibling = self.base / "sibling"
        sibling.mkdir()
        (self.root / ".filetool").symlink_to(sibling, target_is_directory=True)
        self.create("a")
        self.create("b")
        self.cli("--dedupe", "--apply", status=1)
        self.cli("--prefix", "X", "--apply", status=1)
        self.assertEqual(list(sibling.iterdir()), [])
        self.assertTrue((self.root / "a").exists())

    def test_undo_rejects_replaced_parent_directory(self):
        self.create("child/file")
        self.cli("--prefix", "X", "-r", "--apply")
        sibling = self.base / "sibling"
        (self.root / "child").rename(sibling)
        (self.root / "child").symlink_to(sibling, target_is_directory=True)
        self.cli("--apply", undo=True, status=1)
        self.assertTrue((sibling / "Xfile").exists())
