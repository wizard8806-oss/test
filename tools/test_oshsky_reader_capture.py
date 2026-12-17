"""Synthetic, in-memory streams from the 117-tag observation profile."""
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

import check_oshsky_reader_capture as capture
from oshsky_modbus_readonly import crc16


def request(address, count, *, unit=1, function=3):
    raw = struct.pack(">BBHH", unit, function, address, count)
    return raw + struct.pack("<H", crc16(raw))


BLOCKS = ((720, 4), (2100, 26), (2132, 20), (2180, 26), (2206, 2), (2300, 9),
          (2329, 1), (2360, 1), (2500, 14), (2550, 5), (2669, 1), (2800, 26),
          (2840, 17), (2884, 2), (3120, 6), (3610, 18), (3640, 10), (3780, 20))
SESSION = b"".join(request(a, n) for a, n in BLOCKS)


class CaptureTests(unittest.TestCase):
    def test_separate_and_combined_counters(self):
        for count, stream in ((18, SESSION), (17, SESSION[:24] + request(2180, 28) + SESSION[40:])):
            data = capture.inspect_stream(stream * 2)
            self.assertEqual(data["fc03"], count * 2)
            self.assertEqual(data["distinctBlocks"], count)
            self.assertEqual(data["tagsCovered"], 117)

    def test_incomplete_coverage(self):
        data = capture.inspect_stream(SESSION[8:])
        self.assertEqual(data["missingTagStarts"], [720, 721, 722, 723])

    def test_never_skip_unknown_data(self):
        for suffix in (SESSION[:7], b"\0" * 8, request(720, 4, unit=2), request(720, 0),
                       request(720, 29), request(720, 5), request(3778, 1),
                       SESSION[:7] + bytes([SESSION[7] ^ 1])):
            with self.subTest(suffix=suffix), self.assertRaises(ValueError):
                capture.inspect_stream(SESSION + suffix)
        with self.assertRaises(ValueError):
            capture.inspect_stream(b"")

    def test_split_counter_not_repaired_by_later_read(self):
        with self.assertRaisesRegex(ValueError, "two-word"):
            capture.inspect_stream(request(2200, 1) + request(2201, 1) + SESSION)

    def test_writes_and_mixed_functions_are_failures(self):
        for function in (5, 6, 15, 16, 22, 23, 4):
            with self.subTest(function=function), self.assertRaisesRegex(ValueError, "unexpected function"):
                capture.inspect_stream(SESSION + request(2100, 1, function=function) + SESSION)

    def test_cli_does_not_pool_sessions_or_infer_rights(self):
        with tempfile.TemporaryDirectory() as folder:
            a, b = (Path(folder) / n for n in ("a.bin", "b.bin"))
            a.write_bytes(SESSION)
            for second, data, status in ((b, SESSION, 0), (b, SESSION[8:], 1),
                                         (b, SESSION[:-1], 1), (a, SESSION, 1)):
                b.write_bytes(data)
                proc = subprocess.run([sys.executable, "-B", capture.__file__, a, second],
                                      capture_output=True, text=True, timeout=15)
                self.assertEqual(proc.returncode, status, proc.stderr)
                report = json.loads(proc.stdout)
                self.assertFalse(report["writeProtectionProven"])
                self.assertEqual(report["completeInEverySession"], status == 0)
                self.assertEqual(a.read_bytes(), SESSION)
                self.assertEqual(b.read_bytes(), data)


if __name__ == "__main__":
    unittest.main()
