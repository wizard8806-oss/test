"""Sensitivity of the four-read model to the timings of 11 observed incidents."""
from collections import Counter
import csv
import sys

from .combined import windows
from .combined_client import SIZES
from .drain import HOLD_MS, QUIET_MS, RECONNECT_MS
from .recovery_sample import History, ROLES
from .sample_trials import GOOD, replay
from .zero_stream import Rejected


FIELDS = ("case", "reply_delay_ms", "extra_from_close_ms", "variants", "fresh",
          "blocked", "earliest_model_ms", "recorded_counter_gap_ms")


def evaluate(incident, delay):
    # Hypothetical cleanup at the multibyte arrival. No real payload is
    # available for it, and no byte value is known for the extra arrival.
    offset = incident.extra_ms - incident.payload_ms if incident.extra_ms else None
    counts = Counter()
    variants = 256 if offset is not None else 1
    for byte in range(variants):
        try:
            value = replay(History(SIZES), extra_ms=offset, old=bytes([byte]), delay=delay)
        except Rejected:
            counts["blocked"] += 1
        else:
            if value != GOOD:
                raise AssertionError("unexpected result")
            counts["fresh"] += 1
    earliest = (incident.before_ms + incident.payload_ms + RECONNECT_MS + QUIET_MS
                + len(ROLES) * (delay + HOLD_MS + 1))
    return (incident.case, delay, offset if offset is not None else "-", variants,
            counts["fresh"], counts["blocked"], earliest if counts["fresh"] else "-",
            incident.counter_gap_ms)


def results():
    events = windows()
    for delay in (250, 319, 400, 600):
        for event in events:
            yield evaluate(event, delay)


if __name__ == "__main__":
    output = csv.writer(sys.stdout, lineterminator="\n")
    output.writerow(FIELDS)
    output.writerows(results())
