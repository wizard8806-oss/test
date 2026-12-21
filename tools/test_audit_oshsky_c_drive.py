import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import zipfile

import audit_oshsky_c_drive as check


class Review(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.base = Path(work.name)
        self.root = self.base / "Ошский"
        self.archive = self.base / "Ошский.zip"
        (self.root / "PLC").mkdir(parents=True)
        self.project = self.root / "PLC/Насос.pdw"
        self.project.write_bytes(b"abc")

    def pack(self, name="PLC/Насос.pdw", data=b"abc"):
        with zipfile.ZipFile(self.archive, "w") as z:
            z.writestr(name, data)

    def test_published_manifest(self):
        rows = check.cases()
        self.assertEqual(10, len(rows))
        self.assertEqual(7, sum(bool(r["Сопоставить с архивом"]) for r in rows))
        self.assertEqual(1922910978, sum(int(r["Байт в папке"]) for r in rows[:7]))
        self.assertEqual(3291086045, sum(int(r["Байт в папке"]) for r in rows[7:]))

    def test_direct_and_wrapped(self):
        for prefix in ("", "Ошский/"):
            self.pack(prefix + "PLC/Насос.pdw")
            before = self.archive.read_bytes()
            result = check.inspect(self.root, self.archive)
            self.assertEqual(result["status"], "file_content_equal")
            self.assertEqual(result["wrapper"], prefix)
            self.assertEqual(self.project.read_bytes(), b"abc")
            self.assertEqual(self.archive.read_bytes(), before)
            self.assertEqual(set(self.base.iterdir()), {self.root, self.archive})

    def test_inventory_only_and_changed_totals(self):
        row = {"Папка": str(self.root), "Сопоставить с архивом": "",
               "Файлов в папке": "1", "Байт в папке": "4"}
        result = check.audit(row)
        self.assertEqual(result["status"], "inventory_only")
        self.assertFalse(result["inventory_counts_match"])
        self.assertEqual(result["files"]["PLC/Насос.pdw"][0], 3)

    def test_differences_including_equal_sizes(self):
        self.pack(data=b"xyz")
        with zipfile.ZipFile(self.archive, "a") as z:
            z.writestr("forgotten.txt", "in archive")
        (self.root / "new.txt").write_bytes(b"new")
        result = check.inspect(self.root, self.archive)
        self.assertEqual(result["status"], "different")
        self.assertEqual(result["only_folder"], ["new.txt"])
        self.assertEqual(result["only_zip"], ["forgotten.txt"])
        self.assertEqual(result["changed"], ["PLC/Насос.pdw"])

    def test_crc(self):
        self.pack(data=b"unique123")
        self.archive.write_bytes(self.archive.read_bytes().replace(b"unique123", b"unique321"))
        with self.assertRaises(zipfile.BadZipFile):
            check.inspect(self.root, self.archive)

    def test_paths(self):
        for path in ("../outside", "c:/x", "PLC/насос.PDW", "/absolute", "PLC//x"):
            self.pack()
            with zipfile.ZipFile(self.archive, "a") as z:
                z.writestr(path, "extra")
            with self.assertRaises(ValueError):
                check.inspect(self.root, self.archive)

    def test_link(self):
        try:
            (self.root / "shortcut").symlink_to(self.project)
        except OSError:
            self.skipTest("OS does not allow test links")
        with self.assertRaisesRegex(ValueError, "Linked"):
            check.inspect(self.root)

    def test_changed_while_reading(self):
        self.pack()
        original = check.archive_files

        def change(path):
            self.project.write_bytes(b"changed")
            return original(path)

        with patch.object(check, "archive_files", change):
            with self.assertRaisesRegex(ValueError, "changed"):
                check.inspect(self.root, self.archive)


if __name__ == "__main__":
    unittest.main()
