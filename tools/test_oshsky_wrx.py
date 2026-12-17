"""Synthetic checks only. Never use real modem secrets in fixtures."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from xml.parsers import expat

from check_oshsky_wrx import UnknownFormat, main, summary


def fixture(*pairs):
    items = "".join(f"<parameter><name>private-field</name><command>{n}</command>"
                    f"<value>{val}</value></parameter>" for n, val in pairs)
    return f"<model><parameters>{items}</parameters></model>".encode()


class WrxTests(unittest.TestCase):
    def test_single_and_pair(self):
        sample = fixture((1, "ONE"), (2, "TWO"))
        self.assertEqual(summary(sample)["parameters"], 2)
        self.assertTrue(summary(sample, sample)["identical_bytes"])
        report = summary(sample, fixture((2, "TWO"), (1, "ONE")))
        self.assertFalse(report["identical_bytes"])
        self.assertEqual(report["changed_value_elements"], 0)

    def test_changed_and_missing(self):
        report = summary(fixture((1, "old"), (2, "removed")), fixture((1, "new"), (3, "extra")))
        for key in ("only_first", "only_second", "changed_value_elements"):
            self.assertEqual(report[key], 1)

    def test_reject_non_exports(self):
        for data in (b"<configuration/>", fixture(), fixture((2, "a"), (2, "b")),
                     b"<!DOCTYPE model>" + fixture((1, "a")), b"<model>"):
            with self.subTest(data=data), self.assertRaises((UnknownFormat, expat.ExpatError)):
                summary(data)

    def test_cli_keeps_values_private_and_inputs_unchanged(self):
        with TemporaryDirectory() as d:
            a, b = (Path(d) / f"{key}.xml" for key in ("one", "two"))
            a.write_bytes(fixture((1, "hidden-value")))
            b.write_bytes(fixture((1, "test-value")))
            for args, status in [([a], 0), ([a, b], 1), ([a, a], 2)]:
                output = StringIO()
                with patch("sys.argv", ["check", *map(str, args)]), redirect_stdout(output), redirect_stderr(output):
                    self.assertEqual(main(), status)
                for private in ("hidden-value", "test-value", "private-field", d):
                    self.assertNotIn(private, output.getvalue())
            self.assertEqual(a.read_bytes(), fixture((1, "hidden-value")))
            self.assertEqual(b.read_bytes(), fixture((1, "test-value")))


if __name__ == "__main__":
    unittest.main()
