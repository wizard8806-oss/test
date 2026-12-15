"""Regressions for the offline 15 Dec replay. No live OPC or simulator."""
from io import StringIO
import unittest

import analyze_oshsky_scan_budget as scan
from analyze_oshsky_gateway_gaps import events
from oshsky_modbus_readonly import REPLAY_1633_MS, WRITERS


class ScanBudgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables = scan.reports()
        cls.replay = scan.ASSETS / "replay"
        cls.bindings = scan.read(cls.replay / "bindings.csv")

    def test_complete_word_layout_round_trip(self):
        # Use the address as a unique synthetic word. Check both halves,
        # holes, all five writers and absence of duplicate mirror slots.
        blocks = {key: [addr for start, size in runs for addr in range(start, start + size)]
                  for key, runs in scan.BLOCKS.items()}
        self.assertEqual([len(x) for x in blocks.values()], [26, 14, 26, 18, 10, 20, 27, 27])
        slots, writers = set(), {}
        for row in self.tables["layout"]:
            block, ofs = row["logical_block"], row["offset_words"]
            addr, size = row["source_pdu"], row["words"]
            self.assertEqual(blocks[block][ofs:ofs + size], list(range(addr, addr + size)))
            slots.update((block, i) for i in range(ofs, ofs + size))
            if row["original_access"] == "ReadWrite":
                self.assertTrue(block.startswith("R"))
                writers[row["item"].split(".")[-1]] = int(block[1:]) + ofs
        self.assertEqual(writers, WRITERS)
        self.assertEqual(len(slots), 121)
        self.assertEqual(sum(key.startswith("M") for key, _ in slots), 49)

    def test_malformed_map_is_rejected(self):
        for name, change in [
            ("Pump1RunMinutes", dict(words="1")),
            ("Pump1AutoMember", dict(pdu="721")),
            ("Pump1AutoMember", dict(permission="ReadWrite")),
            ("RemotePrepare", dict(permission="ReadOnly")),
            ("ResetScadaConfirm", dict(pdu="3794")),
            ("PlcAliveCounter", dict(pdu="2841")),
        ]:
            with self.subTest(name=name, change=change), self.assertRaises(ValueError):
                scan.layout([dict(row, **change) if row["item"].endswith("." + name) else row
                             for row in self.bindings])

    def test_coverage_skips_sparse_prefix_and_preserves_word_pairs(self):
        def counts(*runs):
            return scan.coverage([dict(source_pdu=start, words=size) for start, size in runs])

        self.assertEqual(counts((0, 1), (17, 1), (26, 2)), [0, 3])
        self.assertEqual(counts((0, 1), (17, 1), (27, 2)), [0, 2, 3])
        self.assertEqual(counts((0, 1), (18, 1), (19, 1), (20, 1)), [0, 3, 4])
        self.assertEqual([r["max_complete_tags"] for r in self.tables["coverage"]],
                         [0, 17, 31, 45, 55, 64, 73, 81, 89, 95, 101, 105, 109, 112, 114, 115, 116, 117])

    def test_nine_replies_in_15s_from_original_events(self):
        with (scan.ASSETS / "intervals/control.csv").open() as stream:
            rx = [e.ms for e in events(stream) if e.kind == "rx"]
        start = scan.ms("16:33:26.760") - scan.ms("16:24:10.166")
        self.assertEqual(sum(start < t <= start + 15000 for t in rx), 9)
        spans = {r["steps"]: r for r in self.tables["spans"] if r["window"] == "control"}
        self.assertEqual([spans[i]["max_ms"] for i in (8, 9, 10, 15)], [12698, 14464, 15434, 19945])
        self.assertEqual(spans[10]["worst_from_ms"], start)
        self.assertEqual(spans[10]["ge_15s"], 1)

    def test_keep_sessions_separate(self):
        stream = StringIO("ms,event,bytes\n0,rx,7\n1,tx,8\n2,rx,7\n3,tx,8\n4,rx,7\n"
                          "5,break,\n20000,rx,7\n20001,tx,8\n20002,rx,7\n20003,tx,8\n20004,rx,7\n")
        self.assertEqual(list(scan.span_rows("example", stream)), [])
        stream.seek(0)
        with self.assertRaises(ValueError):
            list(scan.batch_phases(stream))

    def test_full_batch_ages_for_every_start_offset(self):
        phases = self.tables["phases"]
        for size, hits in ((5, 0), (6, 4), (7, 6), (8, 8)):
            rows = [r for r in phases if r["batch_size"] == size]
            self.assertEqual(len(rows), size)
            self.assertEqual(sum(r["ge_15s"] > 0 for r in rows), hits)
            self.assertEqual(sum(r["complete_pairs"] for r in rows), 2205 - (2 * size - 1))
        ages = [r["max_age_ms"] for r in phases if r["batch_size"] == 8]
        self.assertEqual((min(ages), max(ages)), (18209, 19945))

    def test_counter_change_does_not_refresh_all_items(self):
        rows = self.tables["recovery"]
        self.assertEqual(len(rows), 31)
        self.assertEqual(sum(r["over_15s"] for r in rows), 1294)
        by_time = {r["observed_msk"]: r for r in rows}
        first = by_time["16:33:43.369"]
        self.assertEqual(first["since_observed_move_ms"], 0)
        self.assertEqual(first["counter_stamp_ms"], 6279)
        self.assertEqual(first["mode_ms"], 16609)
        self.assertEqual(first["setpoint_command_ms"], 19196)
        self.assertEqual(first["setpoint_mirror_ms"], 11459)
        self.assertEqual([r["over_15s"] for r in rows[-9:]], [32, 32, 32, 32, 33, 47, 47, 0, 0])
        self.assertEqual(by_time["16:33:50.534"]["oldest_ms"], 5523)
        self.assertEqual(sum(r["over_15s"] > 0 and r["since_observed_move_ms"] < 15000
                             for r in rows), 14)

    def test_do_not_invent_missing_or_future_samples(self):
        sources = scan.read(self.replay / "sources.csv")
        reads = scan.read(self.replay / "reads.csv")
        for key, value in [("quality", "28"), ("source_msk_43", "16:33:44.001")]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                broken = [dict(sources[0], **{key: value})] + sources[1:]
                list(scan.recovery(self.tables["layout"], broken, reads, []))
        with self.assertRaises(ValueError):
            list(scan.recovery(self.tables["layout"], sources, reads[:-2], []))

    def test_windows_replay_against_54_delays_and_all_234_tag_results(self):
        # Rebuild the reported metrics from block coverage and timestamps,
        # excluding the incomplete fourth Device1 batch from publication.
        for scheme in ("base", "split"):
            def data(file):
                return [r for r in scan.read(self.replay / file) if r["scheme"] == scheme]

            frames = data("fc03.csv")
            self.assertEqual(tuple(int(f["target_ms"]) for f in frames), REPLAY_1633_MS)
            ends = {}
            clock = 0
            for f in frames:
                clock += int(f["assumed_before_ms"]) + int(f["target_ms"])
                self.assertEqual(clock, int(f["calculated_end_ms"]))
                ends[f["batch"]] = clock
            if scheme == "split":
                self.assertEqual(sum(f["batch"] == "6" for f in frames), 4)
                ends.pop("6")
            model = {r["tag"]: r for r in data("model.csv")}
            self.assertEqual(len(model), 117)
            for row in self.tables["layout"]:
                tag = row["item"].split(".")[-1]
                addr = row["source_pdu"]
                hits = [f for f in frames if int(f["pdu"]) <= addr
                        and addr + row["words"] <= int(f["pdu"]) + int(f["words"])]
                arrivals = [int(f["calculated_end_ms"]) for f in hits]
                releases = [ends[f["batch"]] for f in hits if f["batch"] in ends]
                metrics = dict(
                    complete_updates=len(releases),
                    max_reply_gap_ms=max(b - a for a, b in zip(arrivals, arrivals[1:])),
                    max_group_gap_ms=max(b - a for a, b in zip(releases, releases[1:])),
                    max_age_on_publish_ms=max(b - a for a, b in zip(arrivals, releases)),
                    max_age_before_next_ms=max(b - a for a, b in zip(arrivals, releases[1:])),
                    right_edge_ms=clock - releases[-1],
                )
                self.assertEqual(metrics, {key: int(model[tag][key]) for key in metrics}, tag)


if __name__ == "__main__":
    unittest.main()
