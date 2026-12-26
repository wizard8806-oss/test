"""Synthetic office recordings with independent block times."""

from datetime import timedelta
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from analyze_oshsky_pump_gaps import analyze, read_recording
from test_compare_oshsky_nights import T, example, point


def tick(delta, value):
    t, r = point(delta)
    r[1], r[15] = "Связь", str(value)
    return t, r


def packet(delta, size):
    stamp = T + timedelta(seconds=delta)
    if not size:
        return stamp, ["", "ERR", "", ""]
    return stamp, ["", "Rx", str(size), "INVALID" if size == 1 else "OK"]


class PumpGaps(unittest.TestCase):
    def test_transition_uses_only_prior_samples_with_separate_times(self):
        def station(t, pv, run, leader):
            stamp, row = point(t, mode=12, run=run)
            row[2], row[12], row[14] = pv, str(leader), "1"
            return stamp, row

        sp = point(0)
        sp[1][1], sp[1][3] = "Уставка", "3,0"
        records = [
            sp, station(1, "1,8", 2, 2), point(2), point(4),
            station(8, "2,0", 3, 1), point(10, "39,8", quality="2"),
            station(11, "2,8", 0, 0), point(12, "30,0", quality="2"),
        ]
        (edge,) = analyze(records, [], [])["zero_to_positive"]
        a, b = edge["last_zero"], edge["first_positive"]
        self.assertEqual((a["time"][-6:], b["hz"], edge["seconds"]), ("04.000", 39.8, 6))
        self.assertEqual(a["station"], dict(time="2026-12-26 00:30:01.000", pv=1.8, leader=2, run_mask=2))
        self.assertEqual(b["station"], dict(time="2026-12-26 00:30:08.000", pv=2.0, leader=1, run_mask=3))
        self.assertEqual(b["setpoint"], dict(time="2026-12-26 00:30:00.000", bar=3.0))
        self.assertEqual(edge["unknown_between"], 0)
        self.assertFalse(analyze(records, [], [], 1)["zero_to_positive"])

    def test_unknown_and_stale_samples_do_not_confirm_a_wake_or_pressure(self):
        on = point(18, "31,0", quality="2")
        bad = point(4, "0,0", quality="0")
        self.assertFalse(analyze([bad, on], [], [])["zero_to_positive"])
        sp = point(0)
        sp[1][1], sp[1][3] = "Уставка", "2,5"
        p = point(16, mode=12, run=2)
        p[1][2], p[1][14] = "2,8", "0"
        records = [sp, point(1), bad, p, on, point(19), point(31, "21", quality="2")]
        first, second = analyze(records, [], [])["zero_to_positive"]
        self.assertEqual((first["seconds"], first["unknown_between"]), (17, 1))
        self.assertIsNone(first["first_positive"]["station"]["pv"])
        self.assertIsNone(first["first_positive"]["setpoint"])
        self.assertIsNone(second["first_positive"]["station"])

    def test_new_invalid_block_cancels_earlier_context(self):
        def setting(t, value):
            stamp, row = point(t)
            row[1], row[3] = "Уставка", value
            return stamp, row

        invalid = point(2, mode=12, run=16)
        invalid[1][2], invalid[1][12], invalid[1][14] = "16,1", "5", "1"
        for value in ("", "0", "3,01", "12", "NaN"):
            records = [setting(0, "3"), point(1), invalid, setting(3, value), point(4, "28", quality="2")]
            (edge,) = analyze(records, [], [])["zero_to_positive"]
            b = edge["first_positive"]
            self.assertIsNone(b["setpoint"]["bar"])
            for key in ("pv", "leader", "run_mask"):
                self.assertIsNone(b["station"][key])

    def test_longest_step_between_request_and_error_without_single_byte(self):
        # Relative to the first 33-byte block. Other logged reads omitted here.
        def tx(delta):
            return T + timedelta(seconds=delta), ["", "Tx", "8", "OK"]

        events = [
            packet(0, 33), packet(8.179, 23), tx(8.186), packet(23.386, 0),
            tx(23.450), packet(24.047, 13), packet(28.775, 33),
        ]
        (gap,) = analyze([point(0), point(28.775)], events, [])["drives"]["gaps"]
        timeline = gap["link_timing"]
        wait = timeline["longest_step"]
        self.assertEqual((wait["start"]["event"], wait["end"]["event"]), ("Tx", "ERR"))
        self.assertEqual(wait["seconds"], 15.2)
        self.assertEqual([e["size"] for e in timeline["first_error"]], [8, None, 8])
        self.assertNotIn("first_single_byte", timeline)
        self.assertEqual((gap["rx"], gap["single_bytes"], gap["errors"]), (2, 0, 1))

    def test_link_context_respects_edges_and_same_millisecond_order(self):
        events = [packet(-1, 1), packet(0, 33), packet(0.047, 1), packet(0.047, 0),
                  packet(22, 33), packet(23, 1)]
        (gap,) = analyze([point(0), point(22)], events, [])["drives"]["gaps"]
        timeline = gap["link_timing"]
        self.assertEqual([e["event"] for e in timeline["first_error"]], ["Rx", "ERR", "Rx"])
        self.assertEqual([e["size"] for e in timeline["first_single_byte"]], [33, 1, None])
        self.assertEqual(timeline["longest_step"]["seconds"], 21.953)
        self.assertEqual((gap["rx"], gap["single_bytes"]), (1, 1))

    def test_wait_with_run_then_output_then_missing(self):
        records = [
            point(0, mode=12, run=2),
            point(1),
            point(7, "27,6", quality="2"),
            point(36.093, "", quality="0"),
            point(63),
        ]
        report = analyze(records, [], [])
        self.assertEqual(report["positive"], 1)
        self.assertEqual(report["first_positive"], ["2026-12-26 00:30:07.000", 27.6])
        self.assertEqual(report["unknown"], 1)
        a, b = report["drives"]["gaps"]
        self.assertEqual((a["seconds"], a["hz_before"], a["hz_after"]), (29.093, 27.6, None))
        self.assertFalse(a["link_spans_edges"])
        self.assertEqual(a["link_timing"], {})
        self.assertEqual((b["hz_before"], b["hz_after"]), (None, 0))
        self.assertEqual(report["drives"]["groups"]["zero"], {"intervals": 1})
        self.assertIsNone(analyze(records, [], [], 1)["first_positive"])

    def test_bounded_heartbeat_gap_with_other_packets(self):
        p = point(0, mode=12, run=2)
        p[1][2], p[1][14] = "2,22", "1"
        records = [p, point(1, "27,6", quality="2"), tick(2, 65533), point(12), point(23), tick(30.883, 26)]
        links = [packet(x, n) for x, n in ((2, 15), (10, 1), (11, 0), (14, 13), (30.883, 7))]
        service = []
        for sec in range(2, 33, 2):
            stamp = T + timedelta(seconds=sec)
            epoch = str(int(stamp.timestamp()))
            service.append((stamp, ["", "READ", "OK", "1", epoch, epoch, "0"]))
        result = analyze(records, links, service)
        self.assertFalse(result["drives"]["gaps"])
        (gap,) = result["counter"]["gaps"]
        self.assertEqual((gap["seconds"], gap["clock_step"], gap["pv_before"]), (28.883, 29, 2.22))
        self.assertEqual(gap["service"], ["updated"])
        self.assertTrue(gap["link_spans_edges"])
        self.assertEqual((gap["rx"], gap["single_bytes"], gap["invalid"], gap["errors"]), (2, 1, 1, 1))

    def test_no_extrapolation_or_missing_as_zero(self):
        p = point(0, mode=12, run=2)
        p[1][2], p[1][14] = "2,22", "0"
        r = analyze([p, point(1, "25", quality="2"), tick(2, 30), tick(17, 45), tick(34, 62)], [], [])
        (gap,) = r["counter"]["gaps"]
        self.assertIsNone(gap["hz_before"])
        self.assertIsNone(gap["pv_before"])
        self.assertIn("log", gap["service"])
        self.assertFalse(r["drives"]["gaps"])
        self.assertFalse(analyze([], [], [])["counter"]["samples"])
        with self.assertRaises(ValueError):
            analyze([point(2), point(1)], [], [])
        with self.assertRaises(ValueError):
            analyze([point(2)], [], [], 5)

    def test_partial_csv_does_not_invent_interval_or_modify_inputs(self):
        _, folder = example(Path(self.enterContext(TemporaryDirectory())))
        before = read_recording(folder, 2)
        with (folder / "Station.csv").open("ab") as stream:
            stream.write(b"2026-12-26 00:40:02;")
        old = {p: p.read_bytes() for p in folder.iterdir()}
        self.assertEqual(before, read_recording(folder, 2))
        self.assertEqual(old, {p: p.read_bytes() for p in folder.iterdir()})


if __name__ == "__main__":
    unittest.main()
