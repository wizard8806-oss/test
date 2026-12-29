"""Deterministic recovery cases with synthetic registers, markers and time."""
from dataclasses import replace
import struct

from .combined_client import SIZES
from .drain_trials import framed, recover, response
from .recovery_sample import History, ROLES, Sample
from .zero_stream import Rejected


GOOD = Sample(65535, 236, 284, 0, 1)
# A plausible delayed sample with unchanged counters but different pressure.
PRIOR = replace(GOOD, pressure_x100=299, frequency_x10=339)


def frame(index, size, values=GOOD, changes=None):
    words = [0] * ((size - 5) // 2)
    if index in (0, 3):
        words[0], words[10] = (values.before if index == 0 else values.after), 1
    elif index == 1:
        words[2], words[3] = values.pressure_x100, 1
    elif index == 2:
        words[1], words[8], words[9] = values.frequency_x10, values.mirror, 27401
        words[11] = 2 if values.frequency_x10 else 1
    for field, value in (changes or {}).items():
        words[field] = value
    return framed(struct.pack(">BBB" + "H" * len(words), 1, 3, size-5, *words))


def ready():
    recovery = recover([(1, response(37, 1700)), (2, b"")])
    recovery.connected(3002)
    return recovery


def replay(history, *, scenario="good", step=0, old=None, delay=319, values=GOOD,
           changes=None, extra_ms=None):
    """Inject an event into one of the four slots or at a fixed offset from close."""
    attempt = history.begin()
    recovery = ready()
    now = 3202
    sample = None
    try:
        for i, size in enumerate(attempt.plan):
            attempt.issue(now, recovery=recovery if i == 0 else None)
            data = frame(i, size, values, changes if i == step else None)
            events = [(now + delay, data)]
            if i == step:
                if scenario == "lost":
                    events = []
                elif scenario == "break":
                    raise Rejected("disconnect")
                elif scenario == "old":
                    events = [(now + 90, old)]
                elif scenario == "both":
                    events.insert(0, (now + 90, old))
                elif scenario == "later":
                    events.append((now + delay + 500, old))
                elif scenario == "zero":
                    events = [(now + 2, b"\0"), (now + delay, data)]
                elif scenario == "crc":
                    events = [(now + delay, data[:-1] + bytes([data[-1] ^ 1]))]
                elif scenario == "split":
                    events = [(now + n + 1, data[n:n+1]) for n in range(len(data))]
                elif scenario != "good":
                    raise ValueError("scenario")
            # Extra isolated byte from the field timing, value unknown.
            # During the quiet period it is discarded. After a request the
            # same bytes must pass the regular parser.
            if extra_ms is not None and now <= 2 + extra_ms <= now + delay + 500:
                events.append((2 + extra_ms, old))
            for at, part in sorted(events, key=lambda pair: pair[0]):
                sample = attempt.advance(at, part)
            if attempt.waiting:
                now = attempt.deadline
                sample = attempt.advance(now)
            if i < len(ROLES)-1 and sample is not None:
                raise AssertionError("partial output")
        return sample
    finally:
        attempt.retire()


def trial_matrix():
    for broken in range(5):
        history = History(SIZES)
        if broken:
            try:
                replay(history, scenario="break", step=broken-1)
            except Rejected as exc:
                assert str(exc) == "disconnect"
        try:
            trial = history.begin()
        except Rejected as exc:
            assert broken == 4 and str(exc) == "exhausted"
            yield broken, (), 0, 0
            continue
        plan = trial.plan
        trial.retire()
        assert not history.seen.intersection(plan) and len(set(plan)) == 4
        # Prior ordinary positions, spent recovery shapes and earlier
        # replies of this very sample are all possible sources of delay.
        checks = 0
        for step in range(4):
            sources = list(SIZES) + sorted(history.seen - set(SIZES)) + list(plan[:step])
            for size in sources:
                for scenario in ("old", "both", "later"):
                    try:
                        replay(History(history.seen), scenario=scenario,
                               step=step, old=response(size, 1700))
                    except Rejected:
                        checks += 1
                    else:
                        raise AssertionError("admitted a delayed or ambiguous reply")
        assert replay(history) == GOOD
        yield broken, plan, 1, checks


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("run without optimization")
    for row in trial_matrix():
        print(*row)
