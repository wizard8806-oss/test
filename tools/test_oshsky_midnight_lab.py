"""Exercise the two isolated simulated slaves without opening ports."""
from datetime import datetime, timedelta
from unittest import TestCase
from unittest.mock import patch

from oshsky_gateway_lab import midnight_lab as lab
from oshsky_gateway_lab.zero_stream import valid_crc


class MidnightLab(TestCase):
    def setUp(self):
        self.events = []
        self.sent = []

    def lane(self, name="A", tags=32, fault=True):
        return lab.Lane(name, tags, fault, lambda *event: self.events.append(event))

    def test_natural_day_change_including_year_boundary(self):
        for d in (datetime(2026, 12, 29), datetime(2026, 12, 31), datetime(2028, 2, 28)):
            then = d + timedelta(days=1)
            for s in (45, 600, 900):
                self.assertEqual(lab.boundary(then - timedelta(seconds=s), "midnight"), then)
            for bad in (0, 44, 901):
                with self.assertRaises(RuntimeError):
                    lab.boundary(then - timedelta(seconds=bad), "midnight")

    def test_day_control_and_no_accidental_rollover(self):
        d = datetime(2026, 12, 29, 12)
        self.assertEqual(lab.boundary(d, "day"), d + timedelta(seconds=45))
        with self.assertRaises(RuntimeError):
            lab.boundary(d.replace(hour=23, minute=59), "day")

    def test_refuse_nonisolated_pc_before_opening_ports(self):
        with patch.object(lab.socket, "if_nameindex", return_value=[(1, "lo"), (2, "other")]), \
                patch.object(lab.socket, "socket") as connect, self.assertRaises(RuntimeError):
            try:
                lab.serve(32, "day", False, None)
            finally:
                connect.assert_not_called()

    def test_split_queries_and_two_cycles(self):
        for tags in (32, 62):
            for branch in "AB":
                lane = self.lane(branch, tags, False)
                frames = (lab.SINGLE,) if lane.single else lab.QUERIES
                self.assertEqual(lane.queries, frames)
                point = -8200
                for cycle in (1, 2):
                    for i, query in enumerate(frames):
                        self.sent.clear()
                        lane.receive(query[:3], point)
                        self.assertIsNone(lane.due)
                        lane.receive(query[3:], point + 1)
                        point = lane.due
                        lane.emit(point - 1, self.sent.append)
                        self.assertFalse(self.sent)
                        lane.emit(point, self.sent.append)
                        reply, = self.sent
                        self.assertEqual(reply[:2], bytes((1, 3)))
                        self.assertEqual(len(reply), 5+2*int.from_bytes(query[4:6], 'big'))
                        self.assertTrue(valid_crc(reply))
                        if lane.single or i == 12:
                            self.assertEqual(int.from_bytes(reply[3:5], "big"), cycle)
                        point += 10
                    self.assertEqual(lane.index, 0)
                self.assertEqual(lane.counter, 2)

    def test_refuse_unexpected_length_order_crc_and_writes(self):
        for bad in (lab.SINGLE, lab.QUERIES[1], b"\x01\x06", lab.QUERIES[0]+b"x",
                    lab.QUERIES[0][:-1] + bytes([lab.QUERIES[0][-1]^1])):
            with self.assertRaises(RuntimeError):
                self.lane("B").receive(bad, 0)

    def test_reject_overlapping_queries(self):
        lane = self.lane()
        lane.receive(lab.SINGLE, -20)
        with self.assertRaises(RuntimeError):
            lane.receive(lab.SINGLE, 0)

    def test_drop_only_once_and_preserve_other_lane(self):
        a, b = self.lane(), self.lane("B")
        a.receive(lab.SINGLE, -7197)
        self.assertTrue(a.dropped)
        b.receive(lab.QUERIES[0], -7197)
        b.emit(-6200, self.sent.append)
        self.assertEqual(len(self.sent), 1)
        self.assertFalse(b.dropped)
        a.emit(7803, self.sent.append)
        self.assertEqual(len(self.sent), 1)
        with self.assertRaises(RuntimeError):
            a.receive(lab.SINGLE, -2100)
        a.close()
        a.receive(lab.SINGLE, 7803)
        a.emit(8200, self.sent.append)
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(a.counter, 1)
        self.assertEqual(b.index, 1)
        self.assertEqual(sum(e[2] == "omit" for e in self.events), 1)

    def test_injection_window(self):
        for ms in (-7200, -7198, -7197, -6000, -5001, -5000, 0):
            lane = self.lane()
            lane.receive(lab.SINGLE, ms)
            self.assertEqual(lane.dropped, -7197 <= ms < -5000)
        self.assertEqual(lab.DROP_AT + 5000, -2197)

    def test_boundary_cycle_only_counts_after_new_first_request(self):
        rows = [(-9000, "B", "sent", 13, 8), (-8200, "B", "sent", 18, ""),
                (-7200, "B", "read", 1, ""), (0, "B", "sent", 13, 9),
                (100, "B", "sent", 18, ""), (1100, "B", "read", 1, ""),
                (7000, "B", "sent", 18, ""), (8000, "A", "read", 1, "")]
        self.assertEqual(lab.observations(rows, "B", 62), dict(
            cycles_before=1, cycles_after=1, first_new_cycle_ms=1100,
            marker_gap_max_ms=9000, last_marker_ms=0))
        self.assertEqual(lab.observations(rows[:5], "B", 32)["cycles_after"], 0)
        self.assertIsNone(lab.observations([], "A", 32)["last_marker_ms"])
