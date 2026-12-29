"""First FC03 read after a 3 s reconnect. Offline scoring of synthetic data.

Times are ms from closing the previous client. The receiver sees only chunks
and clock ticks. Only the separate trial scorer knows which marker is fresh.
"""
import csv
from itertools import product
from pathlib import Path
from typing import NamedTuple

from .combined import sample
from .combined_client import query
from .zero_stream import ReadStream, Rejected

RETRY = 3000
OLD = (2900, 3050, 3150, 3250, 3400, 3650, 3950, 4250, -1)
FRESH = (120, 250, 319, 600, -1)
RULES = ((0, 0), (200, 0), (0, 500), (200, 500))
TRACES = Path(__file__).resolve().parents[2] / "docs/reports/oshsky-reconnect-gateway-20261229.csv"


def decide(sent, hold, chunks, *, pos=1):
    """Discard pre-request bytes. Withhold the first complete frame for hold ms.

    The virtual clock runs to the deadline even for an empty input. Any more
    bytes during a nonzero hold invalidate the candidate, including at expiry.
    A published result cannot be recalled by a later chunk.
    """
    stream = ReadStream()
    stream.request(query(pos), sent)
    candidate = None
    try:
        for at, chunk in chunks:
            if at < sent:
                continue
            if candidate is not None:
                return None if at <= publish else candidate
            candidate = stream.reply(chunk, at)
            if candidate is None:
                continue
            publish = at + hold
            if candidate[1] != 3 or publish >= sent + 5000:
                return None
            if hold == 0:
                return candidate
        if candidate is None:
            stream.tick(sent + 5000)
        return candidate
    except Rejected:
        return None


class Trace(NamedTuple):
    wait_ms: int
    old_target_ms: int
    new_delay_ms: int
    connected_ms: int
    sent_ms: int
    old_rx_ms: int
    new_rx_ms: int


def virtual(wait, delays=FRESH, old_times=OLD):
    sent = RETRY + wait
    for old, delay in product(old_times, delays):
        yield Trace(wait, old, delay, RETRY, sent, old if old >= RETRY else -1,
                    sent + delay if delay >= 0 else -1)


def measured(wait):
    """Recorded end-of-frame times from ReconnectReplay in an isolated Gateway."""
    with TRACES.open(encoding="utf-8", newline="") as f:
        rows = csv.reader(f)
        if tuple(next(rows)) != Trace._fields:
            raise ValueError("unexpected trace schema")
        for row in rows:
            trace = Trace(*map(int, row))
            if trace.wait_ms == wait:
                yield trace


class Result(NamedTuple):
    fresh: int
    stale_with_fresh: int
    stale_alone: int
    rejected: int
    missed_fresh: int


def score(traces, hold, *, fresh_first=False):
    """Old frame first on tied timestamps unless testing the reverse order."""
    old, new = sample(1, 1000), sample(1, 3000)
    fresh = stale_with_fresh = stale_alone = rejected = missed = 0
    for trial in traces:
        parts = [(trial.old_rx_ms, old), (trial.new_rx_ms, new)]
        if fresh_first:
            parts.reverse()
        chunks = sorted((p for p in parts if p[0] >= 0), key=lambda p: p[0])
        result = decide(trial.sent_ms, hold, chunks)
        has_new = trial.new_rx_ms >= 0
        if result == new:
            fresh += 1
        elif result is None:
            rejected += 1
        elif result == old and has_new:
            stale_with_fresh += 1
        elif result == old:
            stale_alone += 1
        else:
            raise AssertionError("unknown frame")
        missed += has_new and result != new
    return Result(fresh, stale_with_fresh, stale_alone, rejected, missed)


if __name__ == "__main__":
    for wait, hold in RULES:
        for source in (virtual, measured):
            print(source.__name__, wait, hold, score(source(wait), hold))
