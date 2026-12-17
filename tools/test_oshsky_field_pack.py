"""Field kit checks that need no private Windows archive or device."""
import json
import unittest

from pack_oshsky_field import PROJECTS, sha, start_page, verify_manifest, windows_files


class FieldPackTests(unittest.TestCase):
    def test_refuse_unsigned_replacement(self):
        with self.assertRaisesRegex(ValueError, "original Windows ZIP"):
            windows_files(b"PK")

    def test_manifest_requires_exact_set(self):
        name = "Памятка.html"
        content = b"field"
        line = f"{sha(content)}  {name}\r\n".encode()
        manifest = "SHA256SUMS.txt"
        kit = {name: content, manifest: b"\xef\xbb\xbf" + line}
        verify_manifest(kit, manifest)
        for change in ({name: b"changed"}, {manifest: line * 2}, {manifest: b""}, {"other": b""}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                verify_manifest(kit | change, manifest)
        with self.assertRaises(ValueError):
            verify_manifest({manifest: line}, manifest)

    def test_only_field_pair_and_export_are_current(self):
        page = start_page().decode()
        records, _ = json.JSONDecoder().raw_decode(page.split("const known = ", 1)[1])
        expected = {key for key, ref in records.items() if ref["current"]}
        self.assertEqual(expected, set(PROJECTS.values()))
        self.assertEqual(len(expected), 3)
        for name, key in PROJECTS.items():
            self.assertIn(name, page)
            self.assertTrue(name.endswith(records[key]["ext"]))


if __name__ == "__main__":
    unittest.main()
