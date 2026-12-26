"""Run the actual code from the offline package with only the standard library."""

from io import BytesIO
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from package_oshsky_pair_117 import kit
from prepare_oshsky_pair_117 import match_profile
from test_oshsky_pair_117 import inputs


class OfficePackage(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        with ZipFile(BytesIO(kit())) as archive:
            self.assertIsNone(archive.testzip())
            archive.extractall(self.root / "Загрузки & архив")
        self.base = self.root / "Загрузки & архив/Kut-Stand-159-Office"
        self.script = self.base / "tools/prepare_oshsky_pair_117.py"
        self.project = self.root / "Документы/Simple-Scada 2/Projects/Kut-Stand"
        self.marker = self.project / "Project.spr"
        self.mbp = self.root / "исходный профиль.mbp"
        self.output = self.root / "LocalAppData/Kut-Stand-159"
        self.output.parent.mkdir()
        (self.project / "Scripts").mkdir(parents=True)
        self.marker.write_bytes(b"test")
        self.originals = inputs()
        self.sources = (
            self.project / "Variables.svr",
            self.mbp,
            self.project / "Scripts/Scripts.ssc",
            self.project / "Trends.str",
        )
        for path, data in zip(self.sources, self.originals, strict=True):
            path.write_bytes(data)
        (self.base / "tools/tkinter.py").write_text('raise ImportError("Tk absent")')

    def invoke(self, source, valid=True):
        result = subprocess.run(
            [sys.executable, "-E", "-S", "-B", "-X", "utf8", self.script, "--prompt"],
            cwd=self.root,
            input=source,
            encoding="utf8",
            capture_output=True,
            timeout=15,
            env={**os.environ, "LOCALAPPDATA": str(self.output.parent)},
        )
        self.assertEqual(result.returncode == 0, valid, result.stderr)
        self.assertEqual(tuple(path.read_bytes() for path in self.sources), self.originals)
        return result.stdout

    def test_cli_with_no_tk_and_quoted_paths(self):
        launcher = (self.base / "Prepare.cmd").read_text("ascii")
        self.assertIn(r"%LOCALAPPDATA%\Programs\Python\Python313\python.exe", launcher)
        self.assertIn(
            r'"%PYTHON%" -E -S -B -X utf8 "%~dp0tools\prepare_oshsky_pair_117.py" --prompt', launcher
        )
        files = f'"{self.marker}"\n"{self.mbp}"\n'
        self.assertIn("117 + 42", self.invoke(files))
        saved = self.output / "Variables.svr"
        self.assertEqual(list(self.output.iterdir()), [saved])
        self.assertEqual(saved.read_bytes(), match_profile(*self.originals))
        self.invoke(files, valid=False)
        self.assertEqual(saved.read_bytes(), match_profile(*self.originals))

    def test_cancel_and_invalid_inputs(self):
        self.invoke("\n")
        self.invoke(f"{self.marker}\n\n")
        self.invoke(f"{self.mbp}\n", valid=False)
        self.invoke(f"{self.marker}\n{self.marker}\n", valid=False)
        self.assertFalse(self.output.exists())
