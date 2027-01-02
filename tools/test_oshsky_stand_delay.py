"""Replay archived timing only. All bytes come from simulation, never a port."""
import csv
import io
import unittest
from collections import Counter
from dataclasses import replace
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from analyze_oshsky_gateway_gaps import PROFILE as ARCHIVE, events
from oshsky_gateway_lab import stand_crc as lab
from oshsky_gateway_lab.stand_delay import PROFILE, QUERY, Session
from oshsky_gateway_lab.station_rtc import millis
from oshsky_gateway_lab.zero_stream import ReadStream, Rejected, valid_crc
from test_oshsky_stand_joint import BIN, CLOCK, words

ROOT = Path(__file__).resolve().parents[1] / "docs/reports"
# Assume a continuous, independently calibrated clock for the longest trace.
TRUST = replace(CLOCK, lifetime_ms=4_000_000)


def table(name):
    with (ROOT / name).open(encoding="utf-8") as file:
        return list(csv.DictReader(file))


def captures():
    # Use SoftFBs words unchanged, including both checksum words.
    result = {}
    for row in table("oshsky-stand-crc-20270102.csv"):
        if row.pop("mode") == "stable":
            data = lab.WORDS.pack(*map(int, row.values()))
            result[int(row["pub_lo"])] = lab.reply(data)
    return result


@lru_cache(maxsize=64)
def generated(t):
    # Synthetic PLC accepts one AI2 and one main row per second on
    # different drives. The two histories are intentionally offset.
    row = words(t)
    for i in range(4):
        ai = t - (t-i) % 4
        main = t - (t-i-2) % 4
        row[11+3*i] = ai//4 + 1
        row[13+3*i] = ai
        row[67+i] = main - 1
        row[71+i] = main//4 + 1
    return lab.reply(lab.publish(row, PROFILE))


def pairs(name, phase, adjust):
    path = ROOT / "assets/oshsky-antenna-50684ff/intervals" / (name+".csv")
    with path.open() as f:
        trace = list(events(f))
    if trace[0].kind == "rx":
        trace.pop(0)
    if trace.pop().kind != "tx":
        raise ValueError("unexpected end")
    shift = 0
    last = -1
    for i, (tx, rx) in enumerate(zip(trace[::2], trace[1::2], strict=True)):
        expected = ARCHIVE[(i+phase) % len(ARCHIVE)]
        if (tx.kind, tx.size, rx.kind, rx.size) != ("tx", 8, "rx", expected):
            raise ValueError("archived pattern changed")
        if not last < tx.ms < rx.ms:
            raise ValueError("timeline")
        start = tx.ms + shift
        if adjust:
            # Extra 8N1 transmission time, rounded up. Retain rx -> next tx gap.
            shift += ((lab.SIZE - rx.size) * 10000 + 9599)//9600
        yield start, rx.ms + shift
        last = rx.ms


def replay(name, phase, adjust):
    session = Session(0, TRUST, BIN)
    counts = Counter()
    last = {}
    max_age = [0]*4
    max_gap = [0]*4
    elapsed = []
    max_block_gap = 0
    prior = None
    for start, stop in pairs(name, phase, adjust):
        elapsed.append(stop-start)
        tx, rx = start+10000, stop+10000
        session.request(tx)
        try:
            event = session.feed(rx, generated(tx//1000))
        except Rejected as error:
            if str(error) != "future or possibly late":
                raise
            counts["age"] += 1
            # Optimistic model: the route can be re-established immediately.
            session = Session(rx, TRUST, BIN)
            continue
        counts[event.status] += 1
        if event.status != "update":
            continue
        if prior is not None:
            max_block_gap = max(max_block_gap, rx-prior)
        prior = rx
        for i, receipt in enumerate(event.values.pressure):
            if receipt is None:
                continue
            if i in last:
                time, bound = last[i]
                max_gap[i] = max(max_gap[i], rx-time)
                max_age[i] = max(max_age[i], bound+rx-time)
            last[i] = rx, receipt.upper_ms
            counts["ai"+str(i+1)] += 1
    elapsed.sort()
    return [name, "8N1" if adjust else "original", len(elapsed), sum(elapsed),
            elapsed[0], elapsed[len(elapsed)//2], elapsed[95*(len(elapsed)-1)//100], elapsed[-1],
            *(counts[k] for k in ("update", "repeat", "age", "before reference", "reference")),
            max_block_gap, *(counts["ai"+str(i)] for i in range(1, 5)), *max_gap, *max_age]


def results():
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(["window", "timing", "pairs", "sum_ms", "min_ms", "median_ms",
                     "p95_ms", "max_ms", "updates",
                     "repeats", "age_rejected", "before_reference", "references",
                     "max_block_gap_ms", *(f"ai{i}_{key}" for key in
                     ("updates", "max_gap_ms", "max_age_at_replacement_ms") for i in range(1, 5))])
    for name, phase in (("A", 7), ("B", 0), ("history", 8), ("control", 0)):
        for adjust in (False, True):
            writer.writerow(replay(name, phase, adjust))
    return out.getvalue()


def one(session, tx, data, elapsed):
    session.request(tx)
    return session.feed(tx+elapsed, data)


def at(text):
    hour, minute, sec, ms = map(int, text.replace(".", ":").split(":"))
    return ((hour*60 + minute)*60 + sec)*1000 + ms


def reconnect(opened, rtt):
    """Only after simulated route verification. One request each second."""
    session = Session(opened, TRUST, BIN)
    block = None
    ai, hz = {}, {}
    for step in range(8):
        tx = opened+step*1000
        event = one(session, tx, generated(tx//1000), rtt)
        if event.values is None:
            continue
        elapsed = tx+rtt-opened
        if block is None:
            block = elapsed
        for targets, values in ((ai, event.values.pressure), (hz, event.values.hz_tenths)):
            for i, value in enumerate(values):
                if value is not None:
                    targets.setdefault(i, elapsed)
        if len(ai) == len(hz) == 4:
            return block, sorted(ai.values()), sorted(hz.values())
    raise AssertionError("incomplete recovery")


class Delays(unittest.TestCase):
    def test_replay(self):
        self.assertEqual(results(), (ROOT / "oshsky-stand-delay-20270102.csv").read_text())

    def test_main(self):
        captured = captures()
        # Source timestamp 18:57:49 for revision 23. Vary calendar phase.
        trust = replace(CLOCK, effective_ms=millis(datetime(2027, 1, 1, 18, 57, 39), 180))
        totals = Counter()
        rows = table("oshsky-main-stages-20261229.csv")
        rows += [r for r in table("oshsky-shared-stages-20261229.csv") if r["case"] == "control"]
        for row in rows:
            s = Session(0, trust, BIN)
            self.assertEqual(one(s, 9000, captured[22], 300).status, "reference")
            if not row["gateway_inbound"]:
                s.request(10000)
                with self.assertRaisesRegex(Rejected, "timeout"):
                    s.tick(15000)
                self.assertIsNone(s.previous)
                totals["silent"] += 1
                continue
            delay = at(row["gateway_inbound"])-at(row["gateway_forward"])
            if delay >= 5000:
                self.assertEqual(row["local_pair_at_input"], "absent")
                with self.assertRaisesRegex(Rejected, "timeout"):
                    one(s, 10000, captured[23], delay)
                totals["late"] += 1
                continue
            totals["fast"] += 1
            self.assertEqual(one(s, 10000, captured[23], delay).status, "update")
            # Check the last admissible and first excluded millisecond.
            limit = 3000 - trust.uncertainty_ms - delay
            self.assertEqual(min(1000, limit), 862 if delay == 1888 else 1000)
            for phase in (min(limit-1, 999), min(limit, 999)):
                other = Session(0, trust, BIN)
                one(other, 9000, captured[22], 300)
                if phase >= limit:
                    with self.assertRaisesRegex(Rejected, "possibly late"):
                        one(other, 10000+phase, captured[23], delay)
                else:
                    self.assertEqual(one(other, 10000+phase, captured[23], delay).status, "update")
        self.assertEqual(totals, {"silent": 3, "late": 6, "fast": 3})

    def test_two_earlier_images_have_valid_crc_and_increasing_counters(self):
        frames = captures()
        trust = replace(CLOCK, effective_ms=millis(datetime(2027, 1, 1, 18, 57, 48), 180))
        # Actual generation is placed at the start of each indicated second.
        # Synthetic old queue, but elapsed times of two archived control rows.
        for opened, limit in ((3000, 3000), (2250, 2000)):
            clock = replace(trust, limit_ms=limit)
            plain = ReadStream()
            strict = Session(opened, clock, BIN)
            for tx, rev, rtt in ((opened, 23, 338), (opened+1000, 24, 350)):
                self.assertEqual(plain.request(QUERY, tx), QUERY)
                self.assertEqual(plain.reply(frames[rev], tx+rtt), frames[rev])
                self.assertEqual(one(strict, tx, frames[rev], rtt).status, "before reference")
            result = lab.receive(frames[24], frames[23], profile=PROFILE, convention=BIN,
                                 trust=clock, now=opened+1350)
            self.assertEqual(result.pressure[3].hundredths_bar, 338)
            self.assertLess(result.age_ms[1], limit)
            self.assertIsNone(strict.previous)

    def test_unseen_reply_from_this_session_can_still_pass(self):
        session = Session(0, TRUST, BIN)
        one(session, 10000, generated(10), 338)
        late = one(session, 12000, generated(11), 350)
        self.assertEqual(late.status, "update")
        self.assertEqual(late.values.age_ms[1], 1600)
        self.assertEqual(one(session, 12500, generated(11), 350).status, "repeat")
        with self.assertRaises(Rejected):
            one(session, 13000, generated(10), 338)
        self.assertTrue(session.stream.closed)

    def test_disconnections(self):
        for start, stop, delta in (("17:27:52.688", "17:29:50.168", 117480),
                                   ("18:14:37.505", "18:15:02.873", 25368),
                                   ("18:29:51.444", "18:30:23.984", 32540),
                                   ("23:45:53.667", "23:46:12.534", 18867),
                                   ("23:46:31.859", "23:47:27.292", 55433)):
            self.assertEqual(at(stop)-at(start), delta)
            old = Session(0, TRUST, BIN)
            one(old, 9000, generated(9), 338)
            self.assertEqual(one(old, 10000, generated(10)[:80], 50).status, "partial")
            old.close()
            restored = 10100+delta
            with self.assertRaisesRegex(Rejected, "closed"):
                old.feed(restored, generated(10)[80:])
            fresh = Session(restored, TRUST, BIN)
            with self.assertRaisesRegex(Rejected, "possibly late"):
                one(fresh, restored, generated(10), 338)
            self.assertIsNone(fresh.previous)

    def test_ready_after_last_reconnection(self):
        for up, pair, lag in (("18:30:23.984", "18:30:33.474", 9490),
                              ("23:47:27.292", "23:47:34.279", 6987)):
            self.assertEqual(at(pair)-at(up), lag)
            for rtt in (338, 350):
                first, ai, hz = reconnect(10000+at(pair)%1000, rtt)
                self.assertEqual(first, 2000+rtt)
                self.assertEqual(ai, [i*1000+rtt for i in range(2, 6)])
                self.assertEqual(hz, ai)

    def test_recovery_with_uncertain_phase(self):
        for phase in (0, 250, 251, 749, 750, 751, 999):
            first, ai, hz = reconnect(10000+phase, 338)
            self.assertEqual(first, 2338 if phase < 750 else 3338)
            self.assertEqual(ai[0], first)
            self.assertEqual(ai[-1], ai[0]+3000)
            self.assertEqual(ai, hz)

    def test_zero_windows(self):
        rows = table("oshsky-combined-windows-20261229.csv")
        self.assertEqual(len(rows), 11)
        extra = 0
        for row in rows:
            first = int(row["first_ms"])
            whole = first+int(row["after_single_ms"])
            s = Session(0, TRUST, BIN)
            one(s, 9000, generated(9), 338)
            self.assertEqual(one(s, 10000, b"\0", first).status, "partial")
            self.assertEqual(s.feed(10000+whole, generated(10)).status, "update")
            if row["extra_ms"]:
                extra += 1
                # Extra byte value unknown, feed before the logged next tx.
                self.assertLess(int(row["extra_ms"]), int(row["next_tx_ms"]))
                with self.assertRaisesRegex(Rejected, "unsolicited"):
                    s.feed(10000+int(row["extra_ms"]), b"\x01")
                self.assertTrue(s.stream.closed)
            broken = Session(0, TRUST, BIN)
            one(broken, 10000, b"\0", first)
            corrupt = bytearray(generated(10))
            corrupt[90] ^= 1
            with self.assertRaisesRegex(Rejected, "CRC"):
                broken.feed(10000+whole, corrupt)
        self.assertEqual(extra, 6)

    def test_overlap_clears_reference(self):
        s = Session(0, TRUST, BIN)
        self.assertEqual(one(s, 10000, generated(10), 321).status, "reference")
        s.request(11000)
        with self.assertRaisesRegex(Rejected, "overlapping"):
            s.request(11010)
        self.assertIsNone(s.previous)
        self.assertTrue(s.stream.closed)

    def test_stand_watchdog(self):
        s = Session(0, TRUST, BIN)
        self.assertEqual(one(s, 10000, generated(10), 321).status, "reference")
        self.assertEqual(one(s, 10524, generated(10), 297).status, "repeat")
        s.request(11024)
        s.tick(11024+193)
        s.close()
        with self.assertRaisesRegex(Rejected, "closed"):
            s.feed(11024+347, generated(11))

    def test_mix_timeout_and_expired_reference(self):
        first, second = generated(10), generated(11)
        mixed = lab.reply(second[3:25]+first[25:49]+second[49:-2])
        self.assertTrue(valid_crc(mixed))
        s = Session(0, TRUST, BIN)
        one(s, 10000, first, 321)
        with self.assertRaisesRegex(Rejected, "source"):
            one(s, 11000, mixed, 347)
        self.assertIsNone(s.previous)
        s = Session(0, TRUST, BIN)
        self.assertEqual(one(s, 10000, first[:-1], 338).status, "partial")
        with self.assertRaisesRegex(Rejected, "timeout"):
            s.feed(15000, first[-1:])
        s = Session(0, replace(TRUST, lifetime_ms=11338), BIN)
        one(s, 10000, first, 338)
        with self.assertRaisesRegex(Rejected, "clock trust"):
            one(s, 11000, second, 338)
        self.assertIsNone(s.previous)

    def test_stale_rows_are_independent(self):
        session = Session(9500, TRUST, BIN)
        old, new = words(10), words(11)
        new[13] -= 1  # AI2 of drive 1
        new[68] -= 1  # main row of drive 2
        for t, row in enumerate((old, new), start=10):
            event = one(session, t*1000, lab.reply(lab.publish(row, PROFILE)), 338)
        self.assertEqual(event.status, "update")
        self.assertEqual([v is None for v in event.values.pressure], [True, False, False, False])
        self.assertEqual(event.values.hz_tenths, (0, None, 5990, 0))
        self.assertEqual(event.values.faults, (0, None, 5, 9))
        self.assertEqual(event.values.states, (3, None, 2, 65535))
