import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from filetool.cli import main


class FileToolCase(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(sandbox.cleanup)
        self.base = Path(sandbox.name)
        self.root = self.base / "my files"
        self.root.mkdir()

    def create(self, name, content=b"sample"):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def cli(self, *arguments, undo=False, status=0):
        argv = ["undo"] if undo else []
        argv.extend([str(self.root), *arguments])
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            try:
                result = main(argv)
            except SystemExit as exit_request:
                result = exit_request.code
        self.assertEqual(result, status, output.getvalue())
        return output.getvalue()

    def logs(self):
        paths = sorted((self.root / ".filetool/logs").glob("*.json"))
        return {path.stem: json.loads(path.read_text(encoding="utf-8")) for path in paths}

    def snapshot(self):
        return {
            path.relative_to(self.root): path.read_bytes() if path.is_file() else None
            for path in self.root.rglob("*")
        }
