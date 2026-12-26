"""Replay the 18 archived MAIN reads with simulated transport, without sockets."""
import csv
from pathlib import Path
import unittest
from unittest.mock import patch

import oshsky_modbus_readonly as reader


ARCHIVE = (Path(__file__).resolve().parents[1] / "docs/reports/assets"
           / "oshsky-antenna-50684ff")


class Stream:
    """Synthetic arrival times in seconds. An empty chunk means an orderly close."""

    def __init__(self, chunks):
        self.chunks = chunks
        self.now = 0.0

    def settimeout(self, seconds):
        self.timeout = seconds

    def sendall(self, request):
        reply = reader.simulator_reply(request, "rtu-over-tcp", 1)
        self.arrivals = list(self.chunks(reply))

    def recv(self, size):
        if not self.arrivals:
            raise TimeoutError
        when, chunk = self.arrivals.pop(0)
        if when > self.now + self.timeout:
            raise TimeoutError
        self.now = when
        if len(chunk) > size:
            self.arrivals.insert(0, (when, chunk[size:]))
        return chunk[:size]


class MainFrames(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with (ARCHIVE / "replay/fc03.csv").open(encoding="utf-8", newline="") as source:
            cls.blocks = [(int(row["pdu"]), int(row["words"])) for row in csv.DictReader(source)
                          if row["scheme"] == "base" and row["batch"] == "1"]
        if len(cls.blocks) != 18:
            raise ValueError("Expected the first complete 117-tag cycle")

    def check_read(self, block, chunks, error=None):
        address, count = block
        stream = Stream(chunks)
        with patch.object(reader.time, "monotonic", lambda: stream.now):
            def read():
                return reader.fc03(stream, "rtu-over-tcp", 1, address, count, timeout=5)
            if error:
                self.assertRaises(error, read)
            else:
                self.assertEqual(read(), [((address + i) * 17 + 7) & 65535 for i in range(count)])

    def test_archived_gateway_timings(self):
        # Sizes and timings are observed. The archived CSV has no payloads.
        sizes = [5 + 2 * words for _, words in self.blocks]
        first_delays = []
        for name in ("A", "B", "history", "control"):
            with self.subTest(window=name):
                with (ARCHIVE / "intervals" / (name + ".csv")).open(newline="") as source:
                    rows = list(csv.DictReader(source))
                if rows[0]["event"] == "rx":
                    rows.pop(0)  # Only the reply is visible at the left edge.
                if rows[-1]["event"] == "tx":
                    rows.pop()
                self.assertEqual(len(rows) % 2, 0)
                pairs = list(zip(rows[::2], rows[1::2]))
                observed = [int(rx["bytes"]) for _, rx in pairs]
                # Resolve the phase from the complete order, never one length.
                offsets = [j for j in range(len(sizes)) if all(
                    size == sizes[(i+j) % len(sizes)] for i, size in enumerate(observed))]
                self.assertEqual(len(offsets), 1)
                for i, (tx, rx) in enumerate(pairs):
                    self.assertEqual((tx["event"], tx["bytes"], rx["event"]), ("tx", "8", "rx"))
                    delay = int(rx["ms"]) - int(tx["ms"])
                    self.assertGreaterEqual(delay, 0)
                    pos = (i + offsets[0]) % len(sizes)
                    if pos == 0:
                        first_delays.append(delay)
                    self.check_read(self.blocks[pos], lambda reply, t=delay: [(t / 1000, reply)])
        self.assertEqual((len(first_delays), min(first_delays), max(first_delays)), (532, 231, 623))

    def test_valid_reply_split_at_every_boundary(self):
        for block in self.blocks:
            self.check_read(block, lambda reply: [(0.4, reply)])
            for split in range(1, 5 + 2 * block[1]):
                self.check_read(block, lambda b, i=split: [(0.02, b[:i]), (0.285, b[i:])])
            for delay in (0.080, 0.082, 0.143, 0.180, 0.216, 0.224, 0.265, 0.269):
                self.check_read(block, lambda b, t=delay: [(0.02, b[:1]), (0.02 + t, b[1:])])

    def test_extra_byte_before_complete_frame(self):
        # A +1 byte surplus and a split at the first byte are distinct cases.
        for block in self.blocks:
            for prefix in range(256):
                self.check_read(block, lambda b, x=prefix: [(0.01, bytes([x])), (0.09, b)],
                                reader.ProtocolError)

    def test_close_timeout_corruption_and_new_stream(self):
        for block in self.blocks:
            for seconds in (0.006, 0.023):
                self.check_read(block, lambda b, t=seconds: [(t, b"")], reader.ProtocolError)
            self.check_read(block, lambda b: [(0.16, b[:1])], TimeoutError)
            self.check_read(block, lambda b: [(0.35, b[:-1] + bytes([b[-1] ^ 1]))],
                            reader.ProtocolError)
            self.check_read(block, lambda b: [(4.999, b)])
            self.check_read(block, lambda b: [(6.467, b)], TimeoutError)
            self.check_read(block, lambda b: [], TimeoutError)
            self.check_read(block, lambda b: [(0.27, b)])


if __name__ == "__main__":
    unittest.main()
