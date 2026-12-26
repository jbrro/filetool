import os
from unittest.mock import patch

from .support import FileToolCase


class RenameTests(FileToolCase):
    def test_help(self):
        self.assertIn("--dedupe", self.cli("--help"))
        self.assertIn("--id", self.cli("--help", undo=True))

    def test_preview_is_read_only(self):
        self.create("PHOTO One.JPG")
        before = self.snapshot()
        output = self.cli("--prefix", "P-", "--lower", "--suffix=-final")
        self.assertIn("PHOTO One.JPG -> P-photo one-final.JPG", output)
        self.assertEqual(before, self.snapshot())

    def test_combined_rules_and_multidot_name(self):
        self.create("img20.raw.JPG")
        self.cli("--replace", r"img(\d+)", r"photo-\1", "--upper", "--prefix", "pre-",
                 "--suffix=-v", "--number", "--start", "99", "--pad", "4", "--apply")
        self.assertEqual((self.root / "pre-PHOTO-20.RAW-v_0099.JPG").read_bytes(), b"sample")

    def test_sorted_numbering_filtered_across_folders(self):
        for name in ["sub/z.JPG", "a.txt", "b.png", "no-extension"]:
            self.create(name)
        self.cli("-r", "--ext", ".jpg", "--ext", "PNG", "--number", "--start", "0", "--apply")
        for name in ["sub/z_001.JPG", "a.txt", "b_000.png", "no-extension"]:
            self.assertTrue((self.root / name).is_file(), name)

    def test_flat_scan_and_hidden_opt_in(self):
        for name in [".env", ".nested/file", "child/inner", "regular"]:
            self.create(name)
        output = self.cli("--prefix", "X")
        self.assertIn("Renames: 1", output)
        output = self.cli("--prefix", "X", "--recursive")
        self.assertIn("Renames: 2", output)
        output = self.cli("--prefix", "X", "--recursive", "--hidden", "--apply")
        self.assertIn("Renames: 4", output)
        self.assertTrue((self.root / ".nested/Xfile").exists())
        self.assertTrue((self.root / "X.env").exists())

    def test_existing_and_planned_collisions(self):
        self.create("img1.jpg", b"first")
        self.create("img2.jpg", b"second")
        self.create("pic3.jpg", b"third")
        self.create("pic.jpg", b"original")
        output = self.cli("--replace", r"\d", "", "--apply")
        self.assertEqual(output.count("SKIP (collision)"), 2)
        self.assertEqual((self.root / "pic.jpg").read_bytes(), b"original")
        self.assertEqual((self.root / "img.jpg").read_bytes(), b"first")
        self.assertEqual((self.root / "img2.jpg").read_bytes(), b"second")

    def test_new_destination_at_move_time_is_not_overwritten(self):
        original = self.create("one")
        link = os.link

        def competing_writer(source, target, **options):
            target.write_bytes(b"theirs")
            link(source, target, **options)

        with patch("filetool.files.os.link", competing_writer):
            self.cli("--prefix", "a", "--apply", status=1)
        self.assertEqual(original.read_bytes(), b"sample")
        self.assertEqual((self.root / "aone").read_bytes(), b"theirs")

    def test_usage_errors(self):
        for options in [[], ["--upper", "--lower"], ["--dedupe", "--upper"],
                        ["--upper", "--keep", "newest"], ["--upper", "--pad", "2"],
                        ["--apply", "--dry-run", "--lower"]]:
            with self.subTest(options=options):
                self.cli(*options, status=2)

    def test_invalid_rule_fails_before_apply(self):
        self.create("test")
        before = self.snapshot()
        for options in [["--replace", "[", ""], ["--number", "--pad", "0"],
                        ["--replace", "test", r"\g<unknown>"], ["--prefix", "../"]]:
            with self.subTest(options=options):
                self.cli(*options, "--apply", status=1)
                self.assertEqual(self.snapshot(), before)
