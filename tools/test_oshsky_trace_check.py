"""Read-only checks on independently delimited office log fragments."""
from datetime import datetime, timedelta
import json
from pathlib import Path
import tempfile
import unittest

from oshsky_gateway_lab.trace_check import both
from oshsky_gateway_lab.drain_trials import framed, request, response
from oshsky_shadow_watch import END, OUTPUT, Observer, watch


def line(ms, data, kind="Rx", branch=b"codex"):
    sec, sub = divmod(ms, 1000)
    return (f"[29-12-2026 19:00:{sec:02d}.{sub:03d}] TRA : ".encode() + branch
            + f"::Device1:(local) {kind}: [{len(data):04d}] {data.hex(' ')}\n".encode())


TX = line(0, request(17), "Tx")
ZERO = line(69, b"\0")
DATA = response(17, 321)
RX = line(261, DATA)


class OfficeObserver(unittest.TestCase):
    def test_overlap_edge_and_rotation(self):
        raw = (TX + ZERO + RX).replace(b"19:00:", b"19:50:")
        observer = Observer()
        now = datetime(2026, 12, 29, 19, 51)
        pending, = observer.window(raw[:-2], now)["updates"]
        self.assertEqual(pending["result"], "end_of_window")
        self.assertFalse(observer.window(raw[:-2], now)["updates"])
        update, = observer.window(raw, now)["updates"]
        self.assertEqual(update, dict(branch="station", sent="2026-12-29T19:50:00.000",
                                    first="2026-12-29T19:50:00.069", expected=17,
                                    first_size=1, received=18, span_ms=192, result="valid_crc"))
        self.assertFalse(observer.window(raw[:-2], now)["updates"])
        self.assertFalse(observer.window(raw[len(TX):], now)["updates"])
        self.assertFalse(observer.window(TX + ZERO + RX, now)["updates"])

    def test_verdict_is_not_payload(self):
        for msg, status in ((line(133, DATA[:-1] + bytes([DATA[-1] ^ 1])), "CRC"),
                            (b" ERR : codex:fault\n", "break"), (TX, "next_request"),
                            (line(600, DATA), "fragment gap")):
            events = {}
            both(TX + ZERO + msg, events)
            self.assertEqual(events["station"][0]["result"], status)
            self.assertNotIn("codex", json.dumps(events))
            self.assertNotIn(DATA.hex(), json.dumps(events))

    def test_expiry_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            ticks = 0

            def advance(seconds):
                nonlocal ticks
                ticks += seconds

            def run():
                watch(None, home, read=lambda _: TX + RX,
                      now=lambda: END - timedelta(seconds=15-ticks),
                      sleep=advance, clock=lambda: ticks)

            run()
            target = home / OUTPUT / "windows.jsonl"
            entries = target.read_bytes().splitlines()
            self.assertEqual(len(entries), 2)
            self.assertTrue(all(json.loads(s)["window"]["station"]["unchanged"] == 1 for s in entries))
            with self.assertRaises(SystemExit):
                run()
            ticks = 0
            with self.assertRaises(FileExistsError):
                run()
            self.assertEqual(target.read_bytes().splitlines(), entries)


class TraceCheck(unittest.TestCase):
    def test_channels_and_encodings(self):
        for encoding in ("utf8", "cp1251"):
            name = "Стенд".encode(encoding)
            counts = both(TX + TX.replace(b"codex", name) + ZERO
                          + RX.replace(b"codex", name) + RX)
            self.assertEqual(counts["station"], dict(reads=1, single_zero=1, after_zero=1))
            self.assertEqual(counts["stand"], dict(reads=1, unchanged=1))

    def test_coalesced_and_split(self):
        for i in range(1, len(DATA)):
            log = TX + line(230, b"\0" + DATA[:i]) + line(231, DATA[i:])
            self.assertEqual(both(log)["station"], dict(reads=1, after_zero=1))
        self.assertEqual(both(TX + line(5, b"\0" + DATA))["station"]["after_zero"], 1)
        self.assertEqual(both(TX + ZERO)["station"]["incomplete"], 1)

    def test_pump2_window_includes_last_crc_byte(self):
        # Only the sizes and Gateway timings are from 20:23 and 20:24.
        # Both the query and the response contents are artificial.
        for size, first, gap in ((9, 301, 207), (57, 101, 253)):
            prefix = line(0, request(size), "Tx") + line(first, b"\0")
            good = response(size, 321)
            bad = good[:-1] + bytes([good[-1] ^ 1])
            for end, frame, verdict in ((gap, good, "valid_crc"),
                                        (500, good, "valid_crc"),
                                        (500, bad, "CRC"),
                                        (501, good, "fragment gap")):
                with self.subTest(size=size, end=end, verdict=verdict):
                    # An intermediate chunk must not restart the 500 ms timer.
                    log = prefix + line(first + gap, frame[:-1]) + line(first + end, frame[-1:])
                    events = {}
                    counts = both(log, events)["station"]
                    event, = events["station"]
                    self.assertEqual(event["span_ms"], end)
                    self.assertEqual(event["received"], size + 1)
                    self.assertEqual(event["result"], verdict)
                    self.assertEqual(counts.get("after_zero", 0), int(verdict == "valid_crc"))

    def test_pump2_extra_prefix_and_delayed_frame(self):
        # Recreate portion sizes and intervals with artificial bytes. Gateway
        # did not record the value of the second single-byte portion.
        for size, gap, extra, verdict in ((15, 99, False, "valid_crc"),
                                          (15, 99, True, "unit"),
                                          (9, 1214, False, "fragment gap"),
                                          (17, 177, False, "valid_crc")):
            with self.subTest(size=size, gap=gap, extra=extra):
                log = line(0, request(size), "Tx") + line(100, b"\0")
                if extra:
                    log += line(100, b"\0")
                log += line(100 + gap, response(size, 321))
                events = {}
                counts = both(log, events)["station"]
                event, = events["station"]
                self.assertEqual(event["result"], verdict)
                self.assertEqual(counts.get("after_zero", 0), int(verdict == "valid_crc"))
                if extra:
                    self.assertEqual(counts["unpaired_rx"], 1)

    def test_bounds_and_errors(self):
        for data in (b"\0" + DATA, DATA + b"\0", DATA[:-1] + bytes([DATA[-1] ^ 1]),
                     response(7, 321), framed(b"\x02" + DATA[1:-2])):
            self.assertEqual(both(TX + ZERO + line(325, data))["station"]["rejected"], 1)
        for ms in (68, 570, 5000):
            self.assertEqual(both(TX + ZERO + line(ms, DATA))["station"]["rejected"], 1)
        self.assertEqual(both(TX + ZERO + line(569, DATA))["station"]["after_zero"], 1)
        self.assertEqual(both(TX + line(5000, DATA))["station"]["rejected"], 1)
        self.assertEqual(both(TX + line(20, framed(b"\x01\x83\x02")))["station"]["exception"], 1)

    def test_no_crossing_attempt_or_error(self):
        for stop in (b" ERR : codex:failure\n", RX.replace(b"0017", b"9999"),
                     b" TRA : codex:session\n", line(211, b"\x01", "Tx")):
            counts = both(TX + ZERO + stop + RX)["station"]
            self.assertEqual((counts["incomplete"], counts["unpaired_rx"]), (1, 1))
        self.assertEqual(both(TX + ZERO + TX + RX)["station"],
                         dict(reads=2, single_zero=1, incomplete=1, unchanged=1))
        self.assertEqual(both(TX + RX[:-1])["station"]["incomplete"], 1)
        self.assertEqual(both(line(142, framed(b"\x01\x06\0\0\0\1"), "Tx"))["station"],
                         dict(excluded_tx=1))
