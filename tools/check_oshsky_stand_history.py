"""Compare both pressure policies on the same isolated 84-word Stand replay."""
from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path

from check_oshsky_stand_combined import BINARY, CLOCK, evaluate, simulate, wire
from oshsky_gateway_lab.stand_history import History
from prepare_oshsky_stand_pressure import PRESSURE_SHA


def compare(rows):
    packets = list(map(wire, rows))
    history = History(packets[0], convention=BINARY, trust=CLOCK, now=500)
    baseline, extra, issued = [], [], set()
    for t, current in enumerate(packets[1:], 1):
        now = 1000*t + 500
        main, old = evaluate(packets[t-1], current, now)
        result = history.push(current, now=now)
        for i, reading in enumerate(result.main):
            assert (reading is None) == (main.faults[i] is None)
            if reading is not None:
                assert (reading.hz_tenths, reading.fault) == (main.hz_tenths[i], main.faults[i])
        if 34 <= t <= 48:
            assert result.main == (None,)*4 and result.analog == (None,)*2
            assert result.selected is None
        if old is not None:
            assert result.selected == old and not result.deferred
            baseline.append(t)
        value = result.selected
        if value is None:
            continue
        key = value.channel, value.count
        assert key not in issued  # no wraps in this short experiment
        issued.add(key)
        assert value.channel == rows[t][21] and value.upper_ms < 5000
        if result.deferred:
            assert old is None and value.upper_ms == 3749
            assert rows[t-2][21] != rows[t-1][21] == value.channel
            assert rows[t-1][2+value.channel] == rows[t][2+value.channel] == value.count
            extra.append(t)
    assert baseline == [5, 8, 20, 32, 50, 53, 56, 59, 62]
    assert extra == [3, 18, 24, 27, 30]  # first selection from 3, then four 1/2 changes
    assert list(map(len, history.analog)) == [10, 16]
    assert list(map(len, history.main)) == [10, 16, 16, 16]
    assert len(issued) == len(baseline) + len(extra)
    print("baseline", len(baseline), "confirmed", len(issued), "deferred at", extra)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("assertions required")
    raw = args.project.read_bytes()
    if sha256(raw).hexdigest() != PRESSURE_SHA:
        parser.error("expected the exact 84-word laboratory copy")
    for silent in (False, True):
        print("no DONE" if silent else "completed with error")
        compare(simulate(raw, silent=silent))
    assert args.project.read_bytes() == raw
