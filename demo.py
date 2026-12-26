"""Exercise the public CLI in a disposable directory under this project."""

import shlex
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory


def run(*arguments):
    command = [sys.executable, "-B", "-m", "filetool", *arguments]
    print(f"\n$ {shlex.join(command)}", flush=True)
    subprocess.run(command, check=True)


def main():
    with TemporaryDirectory(prefix="filetool-demo-", dir=Path.cwd()) as folder:
        root = Path(folder)
        (root / "backup").mkdir()
        originals = {"Notes 01.txt": "first", "Notes 02.txt": "second", "backup/Café copy.txt": "first"}
        for name, content in originals.items():
            (root / name).write_text(content, encoding="utf-8")

        rename = [root.name, "--ext", "txt", "--replace", r" \d+$", "", "--lower", "--number"]
        run(*rename)
        assert not (root / ".filetool").exists()
        run(*rename, "--apply")
        assert (root / "notes_001.txt").is_file()

        dedupe = [root.name, "--dedupe", "--recursive", "--keep", "shortest"]
        run(*dedupe)
        run(*dedupe, "--apply")
        assert not (root / "backup/Café copy.txt").exists()
        run("undo", root.name)
        run("undo", root.name, "--apply")
        run("undo", root.name, "--apply")
        for name, content in originals.items():
            assert (root / name).read_text(encoding="utf-8") == content
    print("\nAll three originals restored. Demo directory cleaned up.")


if __name__ == "__main__":
    main()
