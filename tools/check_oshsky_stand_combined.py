"""Offline only. Replay a pinned Stand project with synthetic drive responses.

The mock provides DONE, ERROR, slot, tag and data. No FUN150, I/O, real clock
or transport. The published image, never the injection history, goes to the
lab decoders. Do not infer conversion time from the PLC receipt time.
"""
from argparse import ArgumentParser
from datetime import timedelta
from hashlib import sha256
from pathlib import Path

from check_oshsky_stand_pressure import BINARY, CLOCK, START, PressureCPU, selection, wire
from oshsky_gateway_lab.stand_block import admit
from oshsky_gateway_lab.stand_pressure import _parse, receive
from oshsky_gateway_lab.zero_stream import Rejected
from prepare_oshsky_stand_pressure import PRESSURE_SHA
from test_oshsky_r1q import PollCPU


def lost(t, slot):
    # Lose AI1 alone, drive 1 main alone, everything, then both rows of drive 1.
    return (90 <= t < 180 and slot == 4 or 210 <= t < 300 and slot == 0
            or 330 <= t < 480 or 510 <= t < 600 and slot in (0, 4))


def simulate(raw, *, second=330, replay_second=False, silent=False,
             inputs=None, fail=lost):
    """100 ms model steps, 10 rows of 300 ms. One publication per second."""
    poll = PollCPU(raw)
    cpu = PressureCPU()
    cpu.set(R2840=65535)  # first rising edge at t=0 matches PollCPU.tick
    program = tuple(selection(raw).values())
    rows = []
    counts = [0] * 6
    first_reply = None
    for t in range(640):
        slot = (t // 3) % 10 if t % 3 == 2 else None
        if silent and 330 <= t < 480:
            slot = None  # no DONE, not even an error completion
        error = slot is not None and fail(t, slot)
        payload = None
        if slot is not None and slot < 6 and not error:
            counts[slot] += 1
            if inputs is not None and slot in (4, 5):
                payload = (inputs(t, slot-3),)
            elif slot == 4:
                analog = second if counts[slot] == 2 else 330
                if counts[slot] == 1:
                    first_reply = (analog,)
                payload = first_reply if replay_second and counts[slot] == 2 else (analog,)
            elif slot == 5:
                payload = (357,)
        poll.tick(t, slot, failed=error, received=payload)
        # PollCPU owns its selector at R3080. Keep that word in its own
        # interpreter, adjacent to the publication guard in PressureCPU.
        cpu.regs.update((k, v) for k, v in poll.regs.items()
                        if k not in (("R", 2840), ("R", 3080)))
        cpu.bits.update(poll.bits)
        cpu.set(M1922=t % 10 < 5, M1924=t == 0)
        row = cpu.run(program, START + timedelta(seconds=t // 10))
        assert not poll.transmissions
        if t % 10:
            assert row == rows[-1]
            continue
        assert row[73:77] + row[3:5] == tuple(counts)
        assert row[:3] == row[-3:] == (1 + t // 10, 0, 1)
        assert row[13] == row[60] == t // 10
        rows.append(row)
    return rows


def evaluate(old, new, now, clock=CLOCK):
    """Independent new receipts. None is not a measured zero."""
    prev, _ = _parse(old, BINARY)
    block, _ = _parse(new, BINARY)
    values = admit(block, prev, trust=clock, now=now)
    try:
        pressure = receive(new, old, convention=BINARY, trust=clock, now=now)
    except Rejected:
        pressure = None
    return values, pressure


def must_reject(old, new, now):
    try:
        evaluate(old, new, now)
    except Rejected:
        return
    raise AssertionError("untrusted publication accepted")


def check(raw):
    rows = simulate(raw)
    frames = list(map(wire, rows))
    events = {}
    drive_totals = [0] * 4
    for t in range(1, len(rows)):
        now = 1000 * t + 500
        old, new = frames[t-1:t+1]
        block, _ = _parse(new, BINARY)
        assert block.stamp == START + timedelta(seconds=t)
        values, pressure = evaluate(old, new, now)
        assert values.age_ms == (0, 750)
        for i, nominal in enumerate((0, 0, 293, 0)):
            advanced = rows[t][73+i] > rows[t-1][73+i]
            assert values.hz_tenths[i] == (nominal if advanced else None)
            assert values.faults[i] == (0 if advanced else None)
            drive_totals[i] += advanced
        if pressure is not None:
            assert pressure.upper_ms < 5000
            events[t] = (pressure.channel, pressure.hundredths_bar)
        must_reject(new, new, now)
        must_reject(new, old, now)
        must_reject(old, new, now + 12000)
        must_reject(old, new, now + 13000)
    print("new main receipts", drive_totals, "pressure receipts", events)
    assert events == {**dict.fromkeys((5, 8, 20, 32, 50, 62), (1, 260)),
                      **dict.fromkeys((53, 56, 59), (2, 314))}
    assert all(row[73:77] + row[3:5] == rows[33][73:77] + rows[33][3:5]
               for row in rows[34:49])
    assert rows[11][21] == 2 and rows[12][21] == 1  # selection can oscillate
    assert rows[4][16] == 1 and rows[4][15] == 260 and 4 not in events
    print(len(rows), "publications,", 4 * (len(rows)-1), "old or late rejected")

    silent = simulate(raw, silent=True)
    for t in range(34, 49):
        previous, current = silent[t-1:t+1]
        values, ai = evaluate(wire(previous), wire(current), t*1000+500)
        assert current[73:77] + current[3:5] == previous[73:77] + previous[3:5]
        assert ai is None and values.hz_tenths == values.faults == (None,)*4
    assert evaluate(wire(silent[49]), wire(silent[50]), 50500)[1].hundredths_bar == 260
    print("15 publications without DONE, then recovery")

    # Two different publications share a calendar second. The skipped
    # receipt may still be new to the reader, but keeps its original age.
    repeated_second = rows[5][:6] + rows[4][6:13] + rows[5][13:]
    must_reject(frames[4], wire(repeated_second), 5500)
    ai = evaluate(frames[4], frames[6], 6500)[1]
    assert ai.count == rows[5][3] == rows[6][3] and ai.upper_ms == 3749
    assert evaluate(frames[5], frames[6], 6500)[1] is None
    assert evaluate(frames[4], frames[7], 7750)[1].upper_ms == 4999
    assert evaluate(frames[4], frames[7], 7751)[1] is None
    print("retained receipt: 4999 ms accepted, 5000 ms withheld")

    # Ground truth in two worlds. In one the analogue word remains 330.
    # In the other it changes to 357 but the previous response is delivered.
    # No extra simulator bit is sent to the PLC or the receiver.
    changed = simulate(raw, second=357)
    cached = simulate(raw, second=357, replay_second=True)
    assert rows == cached
    before, after = map(wire, changed[4:6])
    assert before == frames[4]
    assert evaluate(before, after, 5500)[1].hundredths_bar == 314
    # A later arrival still inside both age bounds is not proof of origin.
    values, ai = evaluate(before, after, 7749)
    assert values.age_ms[1] == 2999 and ai.upper_ms == 4998
    must_reject(before, after, 7750)
    assert evaluate(before, wire(cached[5]), 5500)[1].hundredths_bar == 260

    # Detect transmission damage and inconsistent boundaries. A deliberately
    # torn image assembled *before* CRC is a counterexample, not a field trace.
    damaged = bytearray(after)
    damaged[3 + 2*77] ^= 1
    must_reject(before, bytes(damaged), 5500)
    must_reject(before, wire(changed[5][:-3] + changed[4][-3:]), 5500)
    mixed = changed[5][:77] + changed[4][77:78] + changed[5][78:]
    assert mixed[:3] == mixed[-3:]
    assert evaluate(before, wire(mixed), 5500)[1].hundredths_bar == 260
    print("CRC and boundary errors rejected. Cached and torn data can pass.")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("assertions required")
    source = args.project.read_bytes()
    if sha256(source).hexdigest() != PRESSURE_SHA:
        parser.error("expected exact 84-word laboratory copy")
    check(source)
