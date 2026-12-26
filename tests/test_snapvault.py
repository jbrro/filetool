import hashlib
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from snapvault.cli import main


def digest(data):
    return hashlib.sha256(data).hexdigest()


class SnapVaultTests(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(sandbox.cleanup)
        self.base = Path(sandbox.name)
        self.source = self.base / "my source"
        self.source.mkdir()
        self.repo = self.base / "repo"
        self.objects = self.repo / "objects"
        self.snapshots = self.repo / "snapshots"
        self.dest = self.base / "restored"
        self.cli("init", self.repo)

    def cli(self, *args, status=0):
        output, errors = StringIO(), StringIO()
        with redirect_stdout(output), redirect_stderr(errors):
            try:
                result = main(list(map(str, args)))
            except SystemExit as error:
                result = error.code
        self.assertEqual(result, status, output.getvalue() + errors.getvalue())
        if status:
            self.assertIn("snapvault", errors.getvalue())
        else:
            self.assertEqual(errors.getvalue(), "")
        return output.getvalue() + errors.getvalue()

    def write(self, name, data):
        path = self.source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def save(self):
        output = self.cli("backup", self.source, self.repo)
        snapshot_id = output.splitlines()[0].split()[1]
        manifest = self.snapshots / f"{snapshot_id}.json"
        return json.loads(manifest.read_text(encoding="utf-8"))

    def repo_data(self):
        return {path: path.read_bytes() for path in self.repo.rglob("*") if path.is_file()}

    def test_init_and_empty_repository(self):
        self.cli("init", self.repo)
        self.assertEqual(self.cli("list", self.repo), "")
        self.assertIn("snapshots=0 objects=0 errors=0", self.cli("verify", self.repo))
        self.assertIn("no snapshots", self.cli("restore", self.repo, "latest", self.dest, status=1))
        self.write("keep", b"unrelated")
        self.cli("init", self.source, status=1)
        self.cli("prune", self.source, "--keep", 0, "--apply", status=1)
        self.assertEqual(list(self.source.iterdir()), [self.source / "keep"])

    def test_reject_overlapping_trees(self):
        self.save()
        for path in (self.repo, self.objects, self.base):
            with self.subTest(path=path):
                self.cli("backup", path, self.repo, status=1)
                self.cli("restore", self.repo, "latest", path, "--force", status=1)

    def test_manifest_and_multiblock_binary_roundtrip(self):
        data = bytes(range(256)) * 4097
        path = self.write("文档/a b.bin", data)
        self.write("zero", b"")
        snapshot = self.save()
        self.assertRegex(snapshot["id"], r"^\d{8}T\d{12}Z-[0-9a-f]{12}$")
        entries = {entry["path"]: entry for entry in snapshot["entries"]}
        self.assertEqual(entries["文档/a b.bin"], {
            "type": "file", "path": "文档/a b.bin", "hash": digest(data),
            "size": len(data), "mtime": path.stat().st_mtime_ns,
        })
        self.assertEqual((self.objects / digest(data)).read_bytes(), data)
        self.cli("restore", self.repo, snapshot["id"], self.dest)
        self.assertEqual((self.dest / "文档/a b.bin").read_bytes(), data)
        self.assertEqual((self.dest / "zero").read_bytes(), b"")

    def test_incremental_stats_and_same_size_same_mtime_edit(self):
        changed = self.write("changed", b"old")
        self.write("gone", b"gone")
        self.write("same", b"shared")
        self.save()
        stamp = changed.stat().st_mtime_ns
        changed.write_bytes(b"new")
        os.utime(changed, ns=(stamp, stamp))
        (self.source / "gone").unlink()
        self.write("added", b"shared")
        stats = self.save()["stats"]
        self.assertEqual(stats, {
            "added": 1, "changed": 1, "deleted": 1, "unchanged": 1,
            "added_bytes": 6, "changed_bytes": 3, "deleted_bytes": 4,
            "stored_bytes": 3, "reused_bytes": 12, "skipped_symlinks": 0, "skipped_special": 0,
        })
        self.assertEqual(len(list(self.objects.iterdir())), 4)

    def test_duplicate_content_and_repeated_backup_never_recopy(self):
        self.write("a", b"same")
        self.write("b", b"same")
        first = self.save()
        self.assertEqual(first["stats"]["stored_bytes"], 4)
        self.assertEqual(first["stats"]["reused_bytes"], 4)
        with patch("snapvault.backup.atomic_file", side_effect=AssertionError("unexpected copy")):
            second = self.save()
        self.assertEqual(second["stats"]["reused_bytes"], 8)
        self.assertEqual(second["stats"]["unchanged"], 2)
        self.assertEqual(list(self.objects.iterdir()), [self.objects / digest(b"same")])
        self.assertGreater(second["id"], first["id"])
        listing = self.cli("list", self.repo).splitlines()
        self.assertEqual(listing, [f"{item['id']} files=2 bytes=8" for item in (second, first)])

    def test_empty_tree_and_empty_directories(self):
        self.save()
        self.cli("restore", self.repo, "latest", self.dest)
        self.assertEqual(list(self.dest.iterdir()), [])
        (self.source / "one/two").mkdir(parents=True)
        self.save()
        self.cli("restore", self.repo, "latest", self.dest)
        self.assertTrue((self.dest / "one/two").is_dir())

    def test_restore_preserves_mtimes_after_creating_children(self):
        path = self.write("dir/data", b"payload")
        os.utime(path, ns=(1111111111, 1234567891234567890))
        os.utime(path.parent, ns=(2222222222, 1500000000000000000))
        self.save()
        self.cli("restore", self.repo, "latest", self.dest)
        for relative in ("dir", "dir/data"):
            self.assertEqual((self.source / relative).stat().st_mtime_ns,
                             (self.dest / relative).stat().st_mtime_ns)

    def test_restore_old_snapshot_and_force_merge_latest(self):
        self.write("data", b"old")
        first = self.save()
        self.write("data", b"new")
        self.save()
        self.cli("restore", self.repo, first["id"], self.dest)
        (self.dest / "unrelated").write_bytes(b"keep")
        self.assertIn("--force", self.cli("restore", self.repo, "latest", self.dest, status=1))
        self.assertEqual((self.dest / "data").read_bytes(), b"old")
        self.cli("restore", self.repo, "latest", self.dest, "--force")
        self.assertEqual((self.dest / "data").read_bytes(), b"new")
        self.assertEqual((self.dest / "unrelated").read_bytes(), b"keep")
        self.assertEqual((self.objects / digest(b"old")).read_bytes(), b"old")

    def test_force_replaces_hardlink_without_truncating_other_name(self):
        self.write("file", b"new")
        self.save()
        self.dest.mkdir()
        other = self.base / "sibling"
        other.write_bytes(b"original")
        (self.dest / "file").hardlink_to(other)
        self.cli("restore", self.repo, "latest", self.dest, "--force")
        self.assertEqual(other.read_bytes(), b"original")
        self.assertEqual((self.dest / "file").read_bytes(), b"new")

    def test_force_rejects_type_conflicts_before_writing(self):
        self.write("a", b"new")
        self.write("z/file", b"payload")
        self.save()
        self.dest.mkdir()
        (self.dest / "z").write_bytes(b"not a directory")
        self.cli("restore", self.repo, "latest", self.dest, "--force", status=1)
        self.assertFalse((self.dest / "a").exists())
        self.assertEqual((self.dest / "z").read_bytes(), b"not a directory")

    def test_unsafe_manifest_paths_rejected_before_writes(self):
        self.write("ok", b"payload")
        snapshot = self.save()
        manifest = self.snapshots / (snapshot["id"] + ".json")
        for path in ("", "../spill", str(self.base / "spill"), "dir/../../spill", "./here",
                     "dir//name", "dir/", "C:/spill", "..\\spill", "bad\x00name"):
            with self.subTest(path=path):
                snapshot["entries"][0]["path"] = path
                manifest.write_text(json.dumps(snapshot), encoding="utf-8")
                error = self.cli("restore", self.repo, "latest", self.dest, "--force", status=1)
                self.assertIn("unsafe snapshot path", error)
                self.assertFalse(self.dest.exists())
                self.assertFalse((self.base / "spill").exists())

    def test_invalid_id_hash_and_duplicate_entry(self):
        self.write("item", b"a")
        snapshot = self.save()
        self.cli("restore", self.repo, "../bad", self.dest, status=1)
        manifest = self.snapshots / (snapshot["id"] + ".json")
        entry = snapshot["entries"][0]
        for entries in ([dict(entry, hash="../spill")], [entry, entry],
                        [dict(entry, path="missing/child")], [dict(entry, type="symlink")]):
            snapshot["entries"] = entries
            manifest.write_text(json.dumps(snapshot), encoding="utf-8")
            self.cli("restore", self.repo, "latest", self.dest, status=1)
            self.assertFalse(self.dest.exists())

    def test_destination_symlinks_refused_even_with_force(self):
        self.write("dir/file", b"payload")
        self.save()
        other = self.base / "other"
        other.mkdir()
        self.dest.symlink_to(other, target_is_directory=True)
        for target in (self.dest, self.dest / "child"):
            self.cli("restore", self.repo, "latest", target, "--force", status=1)
        self.dest.unlink()
        self.dest.mkdir()
        (self.dest / "dir").symlink_to(other, target_is_directory=True)
        self.cli("restore", self.repo, "latest", self.dest, "--force", status=1)
        (self.dest / "dir").unlink()
        (self.dest / "dir").mkdir()
        (self.dest / "dir/file").symlink_to(other / "file")
        self.cli("restore", self.repo, "latest", self.dest, "--force", status=1)
        self.assertEqual(list(other.iterdir()), [])

    def test_ignore_globs_comments_and_directory_rules(self):
        self.write(".snapignore", b" # comment\n\n*.tmp\ncache/\nlogs/*.log\n/root.txt\n")
        for name in ("root.txt", "folder/root.txt", "folder/test.tmp", "cache/sub/file",
                     "folder/cache/item", "logs/app.log", "logs/app.txt", "normal/cache"):
            self.write(name, b"content")
        snapshot = self.save()
        self.assertEqual({entry["path"] for entry in snapshot["entries"]},
                         {"folder", "folder/root.txt", "logs", "logs/app.txt", "normal", "normal/cache"})
        self.cli("restore", self.repo, "latest", self.dest)
        self.assertFalse((self.dest / "cache").exists())
        self.assertTrue((self.dest / "normal/cache").is_file())

    def test_source_symlinks_not_followed_including_ignore_file(self):
        self.write("file", b"kept")
        other = self.base / "rules"
        other.write_text("*", encoding="utf-8")
        (self.source / ".snapignore").symlink_to(other)
        (self.source / "loop").symlink_to(self.source, target_is_directory=True)
        (self.source / "broken").symlink_to("missing")
        (self.source / "external").symlink_to(other)
        snapshot = self.save()
        self.assertEqual(snapshot["stats"]["skipped_symlinks"], 4)
        self.assertEqual([entry["path"] for entry in snapshot["entries"]], ["file"])
        self.cli("backup", self.source / "loop", self.repo, status=1)

    @unittest.skipUnless(hasattr(os, "mkfifo"), "needs POSIX FIFO support")
    def test_special_files_skipped(self):
        os.mkfifo(self.source / "pipe")
        self.assertEqual(self.save()["stats"]["skipped_special"], 1)

    def test_verify_checks_multiple_snapshots_and_unreferenced_objects(self):
        self.write("file", b"old")
        self.save()
        self.write("file", b"new")
        self.save()
        self.assertIn("objects=2 errors=0", self.cli("verify", self.repo))
        (self.objects / digest(b"old")).unlink()
        (self.objects / digest(b"new")).write_bytes(b"bad")
        (self.objects / digest(b"orphan")).write_bytes(b"corrupt")
        errors = self.cli("verify", self.repo, status=1)
        self.assertIn("errors=3", errors)
        self.assertIn("missing object: " + digest(b"old"), errors)
        for data in (b"new", b"orphan"):
            self.assertIn("object hash mismatch: " + digest(data), errors)

    def test_bad_object_does_not_overwrite_destination_or_publish_new_snapshot(self):
        self.write("a", b"new")
        self.write("z", b"last")
        self.save()
        self.dest.mkdir()
        (self.dest / "a").write_bytes(b"original")
        (self.objects / digest(b"last")).write_bytes(b"oops")
        self.cli("restore", self.repo, "latest", self.dest, "--force", status=1)
        self.assertEqual((self.dest / "a").read_bytes(), b"original")
        self.assertEqual(list(self.dest.iterdir()), [self.dest / "a"])
        self.cli("backup", self.source, self.repo, status=1)
        self.assertEqual(len(list(self.snapshots.iterdir())), 1)
        self.assertFalse((self.repo / ".write-lock").exists())

    def test_object_symlink_refused_for_read_and_prune(self):
        source = self.write("file", b"payload")
        self.save()
        obj = self.objects / digest(b"payload")
        obj.unlink()
        obj.symlink_to(source)
        self.cli("restore", self.repo, "latest", self.dest, status=1)
        self.cli("verify", self.repo, status=1)
        self.cli("prune", self.repo, "--keep", 0, "--apply", status=1)
        self.assertTrue(obj.is_symlink())

    def test_prune_dry_run_then_apply_keeps_union_of_recent_snapshots(self):
        self.write("shared", b"shared")
        self.write("version", b"old")
        first = self.save()
        self.write("version", b"middle")
        middle = self.save()
        self.write("version", b"new")
        newest = self.save()
        before = self.repo_data()
        plan = self.cli("prune", self.repo, "--keep", 2)
        self.assertIn("dry-run delete_snapshots=1 delete_objects=1 bytes=3", plan)
        self.assertIn(first["id"], plan)
        self.assertEqual(plan, self.cli("prune", self.repo, "--keep", 2, "--dry-run"))
        self.assertEqual(before, self.repo_data())
        applied = self.cli("prune", self.repo, "--keep", 2, "--apply")
        self.assertEqual(plan.replace("dry-run", "applied"), applied)
        self.assertEqual({path.stem for path in self.snapshots.iterdir()}, {middle["id"], newest["id"]})
        self.assertEqual({path.name for path in self.objects.iterdir()},
                         {digest(data) for data in (b"middle", b"new", b"shared")})
        self.cli("verify", self.repo)
        self.cli("restore", self.repo, middle["id"], self.dest)
        self.assertEqual((self.dest / "version").read_bytes(), b"middle")

    def test_prune_orphans_and_zero_retention(self):
        self.write("file", b"data")
        self.save()
        orphan = self.objects / digest(b"orphan")
        orphan.write_bytes(b"orphan")
        self.cli("prune", self.repo, "--keep", 5, "--apply")
        self.assertFalse(orphan.exists())
        self.cli("prune", self.repo, "--keep", 0)
        self.assertTrue(any(self.snapshots.iterdir()))
        self.cli("prune", self.repo, "--keep", 0, "--apply")
        self.assertFalse(any(self.snapshots.iterdir()))
        self.assertFalse(any(self.objects.iterdir()))

    def test_invalid_retention_requires_explicit_choice(self):
        for options in ([], ["--keep", -1], ["--keep", 0, "--a"], ["--keep", 1, "--dry-run", "--apply"]):
            self.cli("prune", self.repo, *options, status=2)

    def test_renamed_manifest_stops_gc_without_skipping_object_checks(self):
        self.write("file", b"payload")
        self.save()
        manifest = next(self.snapshots.iterdir())
        manifest.rename(manifest.with_suffix(".bak"))
        (self.objects / digest(b"payload")).write_bytes(b"damaged")
        before = self.repo_data()
        errors = self.cli("verify", self.repo, status=1)
        self.assertIn(".bak", errors)
        self.assertIn("object hash mismatch", errors)
        self.cli("prune", self.repo, "--keep", 1, "--apply", status=1)
        self.assertEqual(before, self.repo_data())

    def test_missing_retained_object_stops_gc_before_deletion(self):
        self.write("file", b"old")
        self.save()
        self.write("file", b"new")
        self.save()
        (self.objects / digest(b"new")).unlink()
        before = self.repo_data()
        self.cli("prune", self.repo, "--keep", 1, "--apply", status=1)
        self.assertEqual(before, self.repo_data())

    def test_invalid_manifest_stops_gc_and_verify_reports_error(self):
        self.write("file", b"data")
        self.save()
        snapshot = self.save()
        snapshot["entries"].clear()
        manifest = self.snapshots / (snapshot["id"] + ".json")
        for text in (json.dumps(snapshot), "{invalid"):
            manifest.write_text(text, encoding="utf-8")
            before = self.repo_data()
            self.cli("prune", self.repo, "--keep", 1, "--apply", status=1)
            self.assertEqual(self.repo_data(), before)
            self.assertIn(manifest.name, self.cli("verify", self.repo, status=1))

    def test_writer_lock_prevents_competing_writes(self):
        self.save()
        (self.repo / ".write-lock").mkdir()
        self.cli("backup", self.source, self.repo, status=1)
        self.cli("prune", self.repo, "--keep", 0, "--apply", status=1)
        self.assertTrue(any(self.snapshots.iterdir()))
