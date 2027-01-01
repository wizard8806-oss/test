"""Exercise four channels in the archived r1q poll schedule, entirely in RAM.

No replay of physical commands or live transport. Input sequences, timestamps
and success flags are made here for the experiment, not read from the 84 words.
"""
from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path

from oshsky_gateway_lab.stand_four import Input, Observer
from prepare_oshsky_r1q import CANDIDATE
from test_oshsky_r1q import PollCPU

DEST = (212, 216, 217, 218)


def replay(raw, signal, rounds=7):
    cpu = PollCPU(raw)
    last = [Input(0, 0, 0, False)]*4
    frames = []
    for t in range(30*rounds):
        slot = (t//3) % 10 if t % 3 == 2 else None
        ai = slot is not None and 4 <= slot <= 7
        word = None
        if ai:
            i = slot-4
            assert cpu.active()[slot] == (i+1, 1, 1, 13, DEST[i], 4, 4111)
            word = signal(t, i+1)
        cpu.tick(t, slot, failed=ai and word is None,
                 received=(word,) if word is not None else None)
        if ai:
            good = (cpu.bits["M", 602] and not cpu.bits["M", 601]
                    and cpu.regs["D", 300] == slot
                    and cpu.regs["D", 301] == (i+1)*256+3)
            assert good == (word is not None)
            old = last[i]
            if good:
                last[i] = Input(cpu.regs["D", DEST[i]], (old.sequence+1) & 65535,
                                cpu.regs["R", 2840], True)
            else:
                last[i] = Input(old.raw, old.sequence, old.tick, False)
        if slot == 7:
            frames.append((t*100, tuple(last)))
    assert not cpu.transmissions and len(frames) == rounds
    return frames


def check(raw):
    def run(name, signal):
        obs = Observer(spread=10, gap=20)
        frames = replay(raw, signal)
        results = [obs.push(row, round_id=n, now_ms=at)
                   for n, (at, row) in enumerate(frames)]
        assert results[0].state == "baseline"
        print(name, *(v.candidate or v.state for v in results[1:]))
        return frames, results

    def single(name, ch, deviation, first):
        frames, results = run(name + str(ch), lambda t, i:
                              330 + (deviation(t//30) if i == ch else 0))
        assert [r.candidate for r in results] == [None]*first + [ch]*(7-first)
        return frames

    for ch in range(1, 5):
        single("high", ch, lambda n: 17 if n else 0, 3)
        single("low", ch, lambda n: -17 if n else 0, 3)
        single("drift", ch, lambda n: 4*n, 5)
        frames, results = run("fixed"+str(ch), lambda t, i:
                              330 if t < 30 or i == ch else 357)
        assert [r.candidate for r in results] == [None]*3 + [ch]*4
        assert all(r.direction == -1 for r in results[3:])
        if ch == 1:
            fixed = frames

    flat, normal = run("stable", lambda t, i: 330)
    assert all(r.state == "close" for r in normal[1:])
    common, _ = run("common", lambda t, i: (357-27) if t >= 30 else 330)
    assert common == flat
    _, split = run("two-two", lambda t, i: 357 if t >= 30 and i > 2 else 330)
    assert all(r.state == "ambiguous" for r in split[1:])
    # The same observations with actual pressure 2.60 and three high sensors
    # as with actual pressure 3.14 and one stuck low.
    triple, wrong = run("three-high", lambda t, i: 330 + 27*(t >= 30 and i != 1))
    assert triple == fixed and wrong[3].candidate == 1
    # The first channel is read at 4.4 s, second at 4.7 s, then 5.0 and 5.3 s.
    step, rise = run("step", lambda t, i: 330 if t < 45 else 357)
    assert step[:2] == fixed[:2] and rise[1].state == "watch"
    assert all(r.candidate is None for r in rise)
    late, _ = run("one-late", lambda t, i: 330 if t < 43 or t == 44 else 357)
    assert late == step
    periodic, _ = run("periodic", lambda t, i: 357 if t >= 30 and t % 30 >= 16 else 330)
    assert periodic == fixed
    _, restored = run("loss", lambda t, i:
                      None if 60 <= t < 120 and i == 3 else (357 if i == 3 else 330))
    assert [r.state for r in restored[1:]] == [
        "watch", "unavailable", "unavailable", "watch", "watch", "outlier"]
    assert restored[-1].candidate == 3


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("assertions required")
    raw = args.project.read_bytes()
    if sha256(raw).hexdigest() != CANDIDATE:
        parser.error("expected the exact archived r1q")
    check(raw)
    assert raw == args.project.read_bytes()
