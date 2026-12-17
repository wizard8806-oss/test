"""Public regression cases for field-file identification and working poll order."""
from pathlib import Path
import struct
import tempfile
import unittest

from build_manual_no_sensor_pdw import frame
from build_setpoint_feedback_pdw_01 import build
from check_oshsky_cabinet import inspect_panel, inspect_plc
from prepare_setpoint_feedback_01 import ANCHOR, networks
from validate_telemetry_continuity import working_rows

ROOT = Path(__file__).resolve().parents[1]
BASE = (ROOT / "source/plc/station_MC_CM55_900G_04.pdw").read_bytes()


class CabinetFiles(unittest.TestCase):
    def test_archived_files(self):
        later = build(BASE, networks(), ANCHOR)[0]
        for version, raw in (("04", BASE), ("05", later)):
            report = inspect_plc(raw)
            self.assertEqual(report["exact_file"], version)
            self.assertEqual(report["both_blocks"], [version])
        panel = (ROOT / "source/hmi/pump_station_4_37.skm").read_bytes()
        self.assertEqual(inspect_panel(panel)["exact_file"], "4_37")
        self.assertIsNone(inspect_panel(panel[:-1])["exact_file"])

    def test_native_container_and_different_data(self):
        part = frame(BASE)
        copy = bytearray(BASE)
        first, second, end = (part[k] for k in ("first", "second", "checksum"))

        def seal():
            total = sum(copy[first + 4:second]) + sum(copy[second + 4:end])
            struct.pack_into("<H", copy, end, total & 0xffff)
            return inspect_plc(bytes(copy))

        for start, stop in ((first + 4, second), (second + 4, end)):
            for pos in range(start, stop):
                copy[pos] ^= (pos - start) % 256
        report = seal()
        self.assertIsNone(report["exact_file"])
        self.assertEqual(report["both_blocks"], ["04"])
        copy[second + 7] ^= 1
        detail = seal()
        self.assertEqual(detail["program_only"], ["04"])
        self.assertEqual(detail["both_blocks"], [])

    def test_corruption_different_model_and_wrong_reference(self):
        for pos in (0xa0, 0x109, 0x511):
            damaged = bytearray(BASE)
            damaged[pos] ^= 1
            with self.assertRaises(ValueError):
                inspect_plc(damaged)
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / "renamed-r3.pdw"
            fake.write_bytes(BASE)
            with self.assertRaises(ValueError):
                inspect_plc(BASE, fake)


class WorkingTable(unittest.TestCase):
    def setUp(self):
        self.rows = list(range(18))
        self.order = [0, 3, 16, 17, 8, 12, 13, 14, 1, 2, 4, 5, 6, 7, 9, 10, 11, 15]
        self.spans = {"65.00 | MODBUS_MASTER_POLL": bytes.fromhex("f31b26844258")}
        for n, source in enumerate(self.order):
            self.spans[f"65.CNF{3+n:03d}"] = struct.pack(
                ">5H", 0x4f94, 0xf4ce, 0x2804+14*source, 0x2688+14*n, 7)
        for n, source in enumerate(self.order[8:]):
            self.spans[f"65.CNF{28+n:03d}"] = struct.pack(
                ">5H", n//2, 0xf4ce, 0x2804+14*source, 0x26f8+14*(n % 2), 7)

    def test_rom_and_runtime_are_distinct(self):
        original = {"65.00 | MODBUS_MASTER_POLL": bytes.fromhex("f31b28004258")}
        self.assertEqual(working_rows(self.rows, original), self.rows)
        self.assertEqual(working_rows(self.rows, self.spans), self.order)

    def test_wrong_source_slot_and_auxiliary_copy_fail(self):
        for name, offset in (("65.CNF006", 5), ("65.CNF006", 7), ("65.CNF037", 7)):
            bad = bytearray(self.spans[name])
            bad[offset] ^= 2
            with self.assertRaises(AssertionError):
                working_rows(self.rows, self.spans | {name: bad})


if __name__ == "__main__":
    unittest.main()
