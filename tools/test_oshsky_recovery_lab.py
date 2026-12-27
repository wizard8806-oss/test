"""Verify the isolated replay peer with an independent synthetic polling client.

The client can connect only to its own freshly bound loopback listener. A wait
here belongs to the test client. It is not a measurement of the MasterOPC driver.
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import socket
import struct
import sys
from time import sleep
import unittest

from oshsky_modbus_readonly import crc16, fc03

ASSETS = Path(__file__).resolve().parents[1] / "docs/reports/assets/oshsky-pump2-20261227"
sys.path.insert(0, str(ASSETS))
try:
    import recovery as lab
finally:
    sys.path.pop(0)


def trial(seconds, mode="byte", scale=0.01):
    if seconds not in (10, 3, 1):
        raise ValueError("Unknown synthetic wait")
    rows = []
    failures = [i for i, _, _ in lab.positions()]
    groups = lab.cycle_map()
    silent = mode == "silent"
    total = 7 if silent else len(failures)
    index = k = heartbeat = 0
    armed = False
    with socket.socket() as sock, ThreadPoolExecutor(1) as server:
        sock.bind(("127.0.0.1", 0))
        sock.listen(1)
        address = sock.getsockname()
        run = server.submit(lab.serve, sock, mode, rows.append, scale=scale, limit=10 + 170 * scale)
        while index < total or heartbeat < (2 if silent else 5):
            with socket.create_connection(address, timeout=2) as peer:
                for _ in range(40):
                    block, words = groups[k]
                    if armed and index < total and (silent or k + 1 == failures[index]):
                        header = struct.pack(">BBHH", 1, 3, block, words)
                        peer.sendall(header + struct.pack("<H", crc16(header)))
                        if silent:
                            peer.settimeout(5 * scale)
                            try:
                                peer.recv(1)
                            except TimeoutError:
                                pass
                            else:
                                raise ValueError("Expected a timeout, not a disconnect or a reply")
                        else:
                            peer.settimeout(2)
                            if not peer.recv(1):
                                raise ValueError("Missing fragment")
                        # The test peer disconnects and explicitly waits. The replay
                        # listener never initiates either connection or this delay.
                        peer.close()
                        sleep(seconds * scale)
                        index += 1
                        armed = silent or index % 2 == 1
                        k = 0
                        break
                    data = fc03(peer, "rtu-over-tcp", 1, block, words, timeout=2)
                    if k == 12:
                        heartbeat += 1
                        if data != [heartbeat] * words:
                            raise ValueError("Mixed, stale or incomplete counter")
                        armed = True
                        if index == total:
                            break
                    k = (k + 1) % 18
                else:
                    raise ValueError("Did not reach next fault or clock")
        run.result(timeout=2)
    return rows


class Lab(unittest.TestCase):
    def test_eight_events(self):
        for wait, worst, over, residual in [
            (10, 31937, 4, 0), (5, 21937, 4, 3), (3, 17937, 3, 4), (2, 15937, 1, 5), (1, 13937, 0, 9)
        ]:
            gaps, late = lab.scenario(wait)
            self.assertEqual((len(gaps), max(gaps), sum(g >= 15000 for g in gaps), len(late)),
                             (4, worst, over, residual))
            self.assertTrue(all(size == 1 for _, size, _ in late))
        self.assertEqual(len(set(n for n, _, _ in lab.scenario(1)[1])), 7)

    def test_only_reviewed_groups_and_valid_reads(self):
        groups = lab.cycle_map()
        for fn, unit, address, count in [(6, 1, 720, 4), (3, 2, 720, 4), (3, 1, 720, 5), (3, 1, 0, 0)]:
            with self.assertRaises(ValueError):
                lab.request_group(lab.framed(struct.pack(">BBHH", unit, fn, address, count)), groups)
        with self.assertRaises(ValueError):
            lab.request_group(bytes.fromhex("010302D000040000"), groups)
        for i, (address, count) in enumerate(groups):
            pkt = lab.framed(struct.pack(">BBHH", 1, 3, address, count))
            self.assertEqual(lab.request_group(pkt, groups), i + 1)

    def test_two_fragment_models(self):
        for i, (_, length, _) in enumerate(lab.positions()):
            full = lab.sample((length - 5) // 2, i)
            self.assertEqual([(len(buf), delay) for delay, buf in lab.portions("chunks", i, full)],
                             lab.PORTIONS[i])
            self.assertEqual(lab.portions("byte", i, full), [(lab.EVENTS[i][1] - lab.EVENTS[i][0], b"\x01")])

    def test_seven_unanswered_requests(self):
        self.assertEqual(lab.silence(), (119010, 119, 109809, [15885, 15428, 15898, 15418, 15499, 15548]))
        rows = trial(1, "silent")
        self.assertEqual(rows[-1]["event"], "complete")
        self.assertEqual([x["sizes"] for x in rows if x["event"] == "fault"], [[]] * 7)
        self.assertEqual([x["group"] for x in rows if x["event"] == "next_request"], [1] * 7)
        self.assertEqual([x["failures"] for x in rows if x["event"] == "clock_sent"], [7])

    def test_separate_sessions(self):
        for delay, mode in [(10, "byte"), (3, "chunks"), (1, "chunks")]:
            rows = trial(delay, mode)
            self.assertEqual(rows[-1]["event"], "complete")
            self.assertEqual([x["group"] for x in rows if x["event"] == "fault"], [3, 2, 11, 5, 1, 8, 6, 2])
            self.assertEqual([x["group"] for x in rows if x["event"] == "next_request"], [1] * 8)
            self.assertEqual([x["failures"] for x in rows if x["event"] == "clock_sent"], [2, 4, 6, 8])
            self.assertEqual(sum(x["event"] == "connect" for x in rows), 9)


if __name__ == "__main__":
    unittest.main()
