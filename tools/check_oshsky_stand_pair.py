"""Exercise the diagnostic on synthetic inputs to the pinned PLC model only."""
from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path

from check_oshsky_stand_combined import BINARY, CLOCK, simulate, wire
from oshsky_gateway_lab.stand_pair import PairMonitor
from prepare_oshsky_stand_pressure import PRESSURE_SHA


def replay(rows, band=10):
    # These limits illustrate a decision rule, not equipment specifications.
    monitor = PairMonitor(wire(rows[0]), convention=BINARY, trust=CLOCK, now=500,
                          band=band, spacing_ms=3500)
    results = {}
    for t, row in enumerate(rows[1:], 1):
        pair = monitor.push(wire(row), now=t*1000+500)
        if pair is not None:
            results[t] = pair
    return results


def check(raw):
    def trial(label, inputs, fail=lambda t, slot: False):
        # Only the artificial drive sees the injected physical history.
        rows = simulate(raw, inputs=inputs, fail=fail)
        pairs = replay(rows)
        raw_blocks = sum(abs(row[77]-row[79])*2 > 10 for row in rows[2:])
        print(label, len(pairs), sum(p.direction != 0 for p in pairs.values()),
              sum(p.repeated for p in pairs.values()), raw_blocks)
        return rows, pairs

    def step(t):
        return 330 if t < 45 else 357

    print("scenario  pairs  outside  repeated  naive-blocks")
    flat, normal = trial("flat", lambda t, ch: 330)
    assert len(normal) == 21 and all(p.direction == 0 for p in normal.values())

    # At t=4.4 s and t=4.7 s both values were genuine. They carry the same
    # integer tick even though the test pressure changed at t=4.5 s.
    trace, rise = trial("step", lambda t, ch: step(t))
    assert trace[5][78] == trace[5][80] == 4
    assert (rise[5].first, rise[5].second) == (260, 314)
    assert [t for t, pair in rise.items() if pair.direction] == [5]
    assert not any(p.repeated for p in rise.values())

    frozen, stuck = trial("frozen-1", lambda t, ch: 330 if ch == 1 else step(t))
    assert frozen[:6] == trace[:6]
    assert not stuck[5].repeated and stuck[8].repeated
    assert sum(p.repeated for p in stuck.values()) == 19
    assert not any(p.direction for p in replay(frozen, band=54).values())

    # Earlier real step at 4.3 s. The first channel repeats its old data
    # once. Both entire PLC traces coincide with the good step at 4.5 s.
    def delayed(t, ch):
        actual = 357 if t >= 43 else 330
        return 330 if ch == 1 and t == 44 else actual

    late, _ = trial("single-late", delayed)
    assert late == trace

    # Two fresh but phase-locked measurements can look exactly like a bias.
    pulse, alternating = trial("periodic", lambda t, ch: 357 if 16 <= t % 30 < 21 else 330)
    biased, _ = trial("offset-2", lambda t, ch: 330 if ch == 1 else 357)
    assert pulse == biased and alternating[5].repeated
    # Either physical channel could be wrong for that same pair.
    biased_first, _ = trial("offset-1", lambda t, ch: 357 - (27 if ch == 1 else 0))
    assert biased == biased_first

    common, _ = trial("common-error", lambda t, ch: step(t) - (27 if t >= 45 else 0))
    assert common == flat
    outage, recovered = trial("loss-1", lambda t, ch: step(t),
                              fail=lambda t, slot: slot == 4 and 40 <= t < 130)
    assert [t for t in normal if t not in recovered] == [5, 8, 11]
    assert recovered[14].direction == 0 and outage[11][3] == outage[2][3]
    _, both = trial("loss-both", lambda t, ch: step(t),
                    fail=lambda t, slot: 40 <= t < 130)
    assert list(both) == list(recovered)
    print("Indistinguishable traces and recovery checked")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("assertions required")
    source = args.project.read_bytes()
    if sha256(source).hexdigest() != PRESSURE_SHA:
        parser.error("expected the exact 84-word laboratory copy")
    check(source)
    assert args.project.read_bytes() == source
