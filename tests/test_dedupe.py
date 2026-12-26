import os
from unittest.mock import patch

from filetool.dedupe import file_hash

from .support import FileToolCase


class DedupeTests(FileToolCase):
    def test_hash_only_repeated_sizes_and_compare_content(self):
        self.create("one", b"abc")
        self.create("two", b"abc")
        self.create("three", b"xyz")
        self.create("unique", b"abcd")
        before = self.snapshot()
        with patch("filetool.dedupe.file_hash", wraps=file_hash) as hashed:
            output = self.cli("--dedupe")
        self.assertEqual(hashed.call_count, 3)
        self.assertIn("KEEP   one", output)
        self.assertIn("REMOVE two", output)
        self.assertNotIn("three", output)
        self.assertEqual(before, self.snapshot())

    def test_keep_by_path_and_modification_time(self):
        for index, name in enumerate(["first", "z", "last"]):
            path = self.create(name)
            os.utime(path, (100 + index, 100 + index))
        for strategy, name in [("shortest", "z"), ("oldest", "first"), ("newest", "last")]:
            with self.subTest(strategy=strategy):
                self.assertIn(f"KEEP   {name}\n", self.cli("--dedupe", "--keep", strategy))

    def test_multiple_groups_including_empty_files(self):
        for name in ["a", "b"]:
            self.create(name, b"")
            self.create(name + ".big", b"01234567" * 150000)
        output = self.cli("--dedupe", "--apply")
        self.assertIn("Duplicate groups: 2; to quarantine: 2", output)
        self.assertTrue((self.root / "a").exists())
        self.assertFalse((self.root / "b").exists())

    def test_quarantine_preserves_structure_and_is_not_rescanned(self):
        self.create("photo.jpg")
        self.create("child/photo.jpg")
        self.create(".hidden/photo.JPG")
        self.create("child/other.txt")
        self.cli("--dedupe", "--ext", "jpg", "-r", "--hidden", "--apply")
        run_id, = self.logs()
        storage = self.root / ".filetool/quarantine" / run_id
        for name in ["child/photo.jpg", ".hidden/photo.JPG"]:
            self.assertEqual((storage / name).read_bytes(), b"sample")
            self.assertFalse((self.root / name).exists())
        self.assertTrue((self.root / "child/other.txt").is_file())
        output = self.cli("--dedupe", "-r", "--hidden", "--ext", "jpg")
        self.assertIn("Duplicate groups: 0", output)

    def test_changed_keeper_aborts_quarantine(self):
        keeper = self.create("a")
        other = self.create("b")

        def concurrent_edit(path):
            if path == other:
                keeper.write_bytes(b"different now")
            return file_hash(path)

        with patch("filetool.dedupe.file_hash", concurrent_edit):
            self.cli("--dedupe", "--apply", status=1)
        self.assertEqual(other.read_bytes(), b"sample")
        self.assertFalse((self.root / ".filetool").exists())
