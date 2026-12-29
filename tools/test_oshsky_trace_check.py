"""Read-only checks on independently delimited office log fragments."""
import unittest

from oshsky_gateway_lab.trace_check import both
from oshsky_gateway_lab.drain_trials import framed, request, response


def line(ms, data, kind="Rx", branch=b"codex"):
    sec, sub = divmod(ms, 1000)
    return (f"[29-12-2026 19:00:{sec:02d}.{sub:03d}] TRA : ".encode() + branch
            + f"::Device1:(local) {kind}: [{len(data):04d}] {data.hex(' ')}\n".encode())


TX = line(0, request(17), "Tx")
ZERO = line(69, b"\0")
DATA = response(17, 321)
RX = line(261, DATA)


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
