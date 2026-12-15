import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path

from verify_oshsky_r1n_kit import NATIVE, SKM, OLD_PROGRAMS, verify_files, verify_versions


class KitTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        base = Path(work.name)
        self.root, self.out, self.zip = base / "new", base / "copy", base / "test.zip"
        self.root.mkdir()
        (self.root / "Проверка.txt").write_bytes(b"same")
        shutil.copytree(self.root, self.out)
        shutil.make_archive(str(base / "test"), "zip", self.root)

    def test_compare(self):
        self.assertEqual(len(verify_files(self.root, self.zip, self.out)), 1)
        with self.assertRaisesRegex(ValueError, "separate"):
            verify_files(self.root, self.zip, self.root)
        (self.out / "Проверка.txt").write_bytes(b"diff")
        with self.assertRaisesRegex(ValueError, "Extracted"):
            verify_files(self.root, self.zip, self.out)

    def test_zip_difference_and_crc(self):
        with zipfile.ZipFile(self.zip, "w") as z:
            z.writestr("Проверка.txt", b"diff")
        with self.assertRaisesRegex(ValueError, "content"):
            verify_files(self.root, self.zip, self.out)
        self.zip.write_bytes(self.zip.read_bytes().replace(b"diff", b"same"))
        with self.assertRaises(zipfile.BadZipFile):
            verify_files(self.root, self.zip, self.out)

    def test_extra_or_conflicting_path(self):
        for path in ("../outside", "проверка.TXT", "private.fsb", "extra"):
            with zipfile.ZipFile(self.zip, "w") as z:
                z.writestr("Проверка.txt", b"same")
                z.writestr(path, b"extra")
            with self.assertRaises(ValueError):
                verify_files(self.root, self.zip, self.out)

    def test_version_gate(self):
        files = {"PLC/r1n.pdw": (1, NATIVE), "HMI/r1l.skm": (1, SKM),
                 "SCADA/Project.spr": (1, "project"),
                 "SCADA/Scripts/Scripts.ssc": (1, "edited"),
                 "SCADA/Scripts/Compiled/program.exs": (1, "compiled")}
        verify_versions(files, "edited", "compiled")
        for wrong in ("other", *OLD_PROGRAMS):
            with self.assertRaises(ValueError):
                verify_versions(files, "edited", wrong)
        with self.assertRaises(ValueError):
            verify_versions(files, "different", "compiled")
        with self.assertRaises(ValueError):
            verify_versions({**files, "PLC/draft.pdw": (1, "draft")}, "edited", "compiled")


if __name__ == "__main__":
    unittest.main()
