"""Replay saved Oshsky schedules and quality with synthetic completions only.

python -B tools/test_oshsky_r1q.py r1m.pdw r1q.pdw
No FUN150, driver, real-time CPU, operator or write path is executed.
"""
import sys
import unittest
from pathlib import Path

from audit_oshsky_r1m import PDW, checked, indexed, short
from build_cascade_r10 import bit, mov, r, w
from build_oshsky_cascade_r3 import network_inventory
from build_oshsky_native_fault import AUX, CORE
from build_oshsky_without_cl50 import remove_reviewed_networks
from check_oshsky_cabinet import KNOWN_PROJECTS, PLC_FILES, inspect_plc
from prepare_oshsky_r1n import compare_saved
from prepare_oshsky_r1q import CANDIDATE, POLL, check_bus, long_cycle_overrides
from validate_oshsky_stop4_capture import TableCPU, replay_recorders
from validate_telemetry_continuity import poll_rows
from validate_three_pump_pdw_candidate import Machine as Logic


class PollCPU(TableCPU):
    def __init__(self, raw):
        super().__init__()
        part, codes = indexed(raw)
        self.rows = poll_rows(part["records"], pumps=4)
        self.net = {short(k): v for k, v in codes.items()
                    if k.startswith(("65.CNF", "65.T", "65.I", "65.C001N006"))}
        # Two different reset rungs have the same short label 65.08.
        self.link = [body for name, body in codes.items()
                     if name.startswith("65.") and any(tag in name for tag in (
                         "_COMM_OK_", "_RESPONSE_PULSE", "_COMM_WATCHDOG", "_COMM_TIMEOUT_RESET"))]
        assert len(self.link) == 20
        for i, row in enumerate(self.rows):
            for j, word in enumerate(row):
                self.regs["R", 5002 + 7*i + j] = word
        self.guards = {3649: 0x1a2b, 3779: 0x2b3c, 3780: 0x3c4d}
        for n, value in self.guards.items():
            self.put(r(n), value)
        self.boot()

    def boot(self):
        self.bits["M", 1924] = True
        for i in range(1, 23):
            self.execute(self.net[f"65.CNF{i:03}"])
        self.bits["M", 1924] = False
        self.execute(self.net["65.C001N006"])  # Constant one in the saved program.

    def select(self, result):
        self.regs["D", 300] = result
        self.execute(self.net["65.T000"])
        for i in range(23, 39):
            name = f"65.CNF{i:03}"
            if name in self.net:
                self.execute(self.net[name])

    def active(self):
        assert all(self.get(r(n)) == value for n, value in self.guards.items())
        assert self.get(r(3778)) == self.rows[16][0]  # Last boot BMOV copies n+1 words.
        assert self.get(r(3650)) == 0xa550
        header = self.get(r(3651))
        assert header in (0x070a, 0x0712)
        return [tuple(self.get(r(3652 + 7*i + j)) for j in range(7))
                for i in range(header & 255)]

    def tick(self, tick, slot=None, failed=False, captured=None, received=None):
        # One 100 ms timer tick. Inject only a response, never run the bus worker.
        if received is not None:
            assert slot is not None and not failed
        self.bits["M", 602] = slot is not None
        self.bits["M", 601] = failed
        if slot is not None:
            rows = self.active() if captured is None else captured
            drive = rows[slot][0]
            self.regs["D", 301] = drive*256 + 3
            if received is not None:
                count, kind, start = rows[slot][2:5]
                assert count == len(received)
                bank = {12: "R", 13: "D"}[kind]
                for j, word in enumerate(received):
                    self.regs[bank, start+j] = word
            elif slot < 4 and not failed:
                self.regs["R", 2803 + 8*slot] = 293 if drive == 3 else 0
                self.regs["R", 2806 + 8*slot] = 143 if drive == 3 else 0
            self.regs["D", 300] = slot + (0x0a00 if failed else 0)
        for code in self.link:
            self.execute(code)
        self.regs["R", 2840] = tick // 10
        self.execute(self.net["65.CNF048"])
        for name in ("65.I001", "65.I002"):
            self.execute(self.net[name])
        self.select(self.regs.get(("D", 300), 0))
        for i in range(4):
            group = [self.net[f"65.T{9*i+j:03}"] for j in range(1, 10)]
            # Model only the rising-edge contact between DONE and the own pulse.
            prev = self.bits.get(("M", 1740+i), False)
            self.execute(group[0])
            assert group[1] == w(0xe000) + bit("ORG", 1740+i) + bit("OUT", 1744+i)
            self.bits["M", 1744+i] = self.bits["M", 1740+i] and not prev
            self.execute(group[2])
            for code in group[3:]:
                Logic.execute(self, code)
        for n in range(49, 79):
            self.execute(self.net[f"65.CNF{n:03}"])
        return tuple(self.get(r(2510+i)) for i in range(4))


def rotation(raw):
    cpu = PollCPU(raw)
    core = [cpu.rows[i] for i in CORE]
    aux = [cpu.rows[i] for i in AUX]
    assert cpu.active() == core + aux[:2]
    slots = set()
    for mask in range(16):
        cpu.boot()
        for i in range(4):
            cpu.bits["M", 1748+i] = bool(mask & (1 << i))
        for step in range(1, 11):
            for slot in range(10):
                prior = cpu.active()
                cpu.select(slot | (0x0a00 if step % 2 == 0 else 0))
                if slot != 1:
                    assert cpu.active() == prior
                else:
                    offset = 2*(step % 5)
                    assert cpu.active() == core + aux[offset:offset+2]
                    assert all(row[1] == 1 for row in cpu.active())
                    slots.update(i for i, row in enumerate(cpu.active()) if row[0] == 4)
                # Same result visible through multiple scans must not advance twice.
                current = cpu.active()
                cpu.select(slot)
                assert cpu.active() == current
    assert not cpu.transmissions
    assert sorted(slots) == [3, 7, 9]
    return sorted(slots)


def scans(raw, ticks=(4, 4, 3), passes=12, latch_at_start=False, reject=None):
    """Yield each scan before advancing the same CPU. Times are assumptions."""
    cpu = PollCPU(raw)
    t = 0
    for _ in range(passes):
        captured = cpu.active() if latch_at_start else None
        slot, count = 0, len(cpu.active())
        while slot < count:
            delay = ticks[slot % len(ticks)]
            for age in range(delay):
                done = slot if age == delay-1 else None
                failed = reject is not None and done is not None and reject(t, slot)
                q = cpu.tick(t, done, failed, captured)
                yield t, cpu, q
                t += 1
            if not latch_at_start:
                count = len(cpu.active())
            slot += 1


def replay(raw, ticks=(4, 4, 3), passes=12, latch_at_start=False):
    history = []
    for t, cpu, status in scans(raw, ticks, passes, latch_at_start):
        if t >= 50:
            # Successful pressure and other replies can keep a drive's link
            # up even while its seven-word sample is too old to show.
            assert all(cpu.bits["M", 610+i] for i in range(4))
        history.append(status)
    # Skip the initial population of the four independent samples.
    first = history.index((1, 1, 2, 1))
    return history[first:]


def losses(raw):
    for drive in range(4):
        cpu = PollCPU(raw)
        for i in range(4):
            cpu.tick(0, i)
        assert cpu.get(r(2502)) == 293 and cpu.get(r(2506)) == 143
        assert cpu.tick(1) == (1, 1, 2, 1)
        assert all(cpu.bits["M", 610+i] for i in range(4))
        assert cpu.tick(2, drive+4, failed=True) == (1, 1, 2, 1)
        assert not cpu.bits["M", 610+drive]  # Link and sample quality are independent.
        cpu.tick(3)
        status = cpu.tick(4, drive, failed=True)
        assert [i for i, q in enumerate(status) if not q] == [drive]
        assert not cpu.get(r(3616+drive))
        cpu.tick(5)
        cpu.put(r(3624+drive), 65535)
        assert cpu.tick(6, drive) == (1, 1, 2, 1)
        assert cpu.bits["M", 610+drive]
        assert cpu.get(r(3624+drive)) == 1
        for t in range(7, 56):
            assert cpu.tick(t)[drive]
        assert cpu.tick(56)[drive] == 0 and not cpu.get(r(3616+drive))
        assert not cpu.bits["M", 610+drive]
        assert cpu.tick(57, drive)[drive] and cpu.get(r(3616+drive)) == 1


def single_responder(raw):
    """Only drive 1 replies. Times are synthetic slot durations in 100 ms ticks."""
    for wait, max_sample, max_reply in ((4, 38, 23), (6, 54, 33), (10, 86, 53)):
        cpu = PollCPU(raw)
        replies, samples = [], []
        stale = link_lost = False
        t = 0
        for sweep in range(12):
            rows = cpu.active()
            assert len(rows) == 10 and rows[0][:3] == (1, 1, 7)
            for slot, row in enumerate(rows):
                failed = row[0] != 1
                ticks = wait if failed else 3
                for step in range(1, ticks+1):
                    t += 1
                    done = step == ticks
                    q = cpu.tick(t, slot if done else None, failed=done and failed, captured=rows)
                    if sweep >= 3:
                        assert not any(q[1:])
                        stale |= not q[0]
                        link_lost |= not cpu.bits["M", 610]
                if not failed:
                    replies.append(t)
                    if slot == 0:
                        samples.append(t)
        assert max(b-a for a, b in zip(samples, samples[1:])) == max_sample
        assert max(b-a for a, b in zip(replies, replies[1:])) == max_reply
        assert (stale, link_lost) == (max_sample > 50, max_reply > 50)


def exercise(old, candidate):
    source = checked(old, PDW)
    expected, _ = remove_reviewed_networks(source, long_cycle_overrides())
    saved = candidate.read_bytes()
    compare_saved(expected, saved)
    assert inspect_plc(saved)["both_blocks"] == ["r1q-offline"]
    slots = rotation(saved)
    cases = replay_recorders(network_inventory(saved)[2], slots)
    print("Drive 4 slots", slots, "recorder cases", len(cases))
    losses(saved)
    for raw in (source, saved):
        single_responder(raw)
    print("PASS drive 1 only, three synthetic waits for each revision")
    for latch in (False, True):
        for label, code in (("r1m", source), ("r1q", saved)):
            history = replay(code, latch_at_start=latch)
            missing = [sum(q[i] == 0 for q in history) for i in range(4)]
            print(label, "length at", "start" if latch else "slot 1",
                  "ticks", len(history), "missing per drive", missing)
            assert all(missing) if label == "r1m" else not any(missing)
    assert all(all(q) for q in replay(saved, (2,)))
    assert any(not q[2] for q in replay(saved, (6,)))
    print("PASS rotation, independent failures, expiry, recovery and delayed replies")


class Changes(unittest.TestCase):
    def test_only_two_overrides(self):
        edits = long_cycle_overrides()
        self.assertEqual(set(edits), {"65.CNF026", "65.CNF027"})
        self.assertEqual(edits["65.CNF026"][:-6], edits["65.CNF027"][:-6])
        self.assertTrue(edits["65.CNF026"].endswith(mov(r(3651), 0x0712)))
        self.assertTrue(edits["65.CNF027"].endswith(mov(r(3630), 0)))
        self.assertEqual(sum(map(len, edits.values())), 60)

    def test_wrong_inputs_rejected(self):
        from prepare_oshsky_r1q import prepare
        other = Path(__file__)
        with self.assertRaisesRegex(ValueError, "Different source"):
            prepare(other, other)

    def test_cabinet_checker_distinguishes_the_files(self):
        self.assertEqual(PLC_FILES[PDW], "r1m")
        self.assertEqual(KNOWN_PROJECTS[CANDIDATE], "r1q-offline")
        self.assertNotIn(CANDIDATE, PLC_FILES)

    def test_only_duplicate_receive_destinations_may_disappear(self):
        row = dict(label=POLL, slot=8, start=10, count=1)
        before = dict(workerCount=12, romTableCount=9, unresolvedPointers=[],
                      unexpectedReceiveWriters=[], descriptorWords={POLL: 128},
                      receiveRanges=[row, dict(row, slot=10)], transmitRanges=[])
        after = dict(before, descriptorWords={POLL: 72}, receiveRanges=[row])
        check_bus(before, after)
        with self.assertRaisesRegex(ValueError, "transmit buffers"):
            check_bus(before, dict(after, transmitRanges=[row]))
        before["receiveRanges"][1]["start"] += 1
        with self.assertRaisesRegex(ValueError, "Lost a read destination"):
            check_bus(before, after)


if __name__ == "__main__":
    if len(sys.argv) == 3:
        exercise(Path(sys.argv[1]), Path(sys.argv[2]))
    else:
        unittest.main()
