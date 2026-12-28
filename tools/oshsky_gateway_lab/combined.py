"""Counterfactual V4/B replay of the eleven night windows, no live inputs.

Virtual time starts at the problem request. Original timestamps are used up
to the candidate frame. After that, the trial uses explicitly synthetic data.
"""
import csv
from dataclasses import dataclass
from pathlib import Path
import struct

from .combined_client import COUNTER, NORMAL_MS, PAUSE_MS, SIZES, query
from .zero_stream import ReadStream, Rejected
from oshsky_modbus_readonly import crc16

WINDOWS = Path(__file__).resolve().parents[2] / "docs/reports/oshsky-combined-windows-20261229.csv"


@dataclass(frozen=True)
class Window:
    case: int
    position: int
    counter_gap_ms: int
    first_ms: int
    after_single_ms: int
    expected_bytes: int
    extra_ms: int
    next_tx_ms: int
    next_reply_ms: int
    next_reply_bytes: int
    before_ms: int
    after_ms: int

    @property
    def payload_ms(self):
        return self.first_ms + self.after_single_ms

    def __post_init__(self):
        if not (1 <= self.position <= 18 and self.expected_bytes == SIZES[self.position-1]
                and self.next_reply_bytes == SIZES[0] and self.before_ms >= 0
                and 0 < self.first_ms < self.payload_ms < 5000 < self.next_tx_ms
                and 0 < self.next_reply_ms <= self.after_ms
                and self.before_ms + self.next_tx_ms + self.after_ms == self.counter_gap_ms
                and (not self.extra_ms or self.payload_ms < self.extra_ms < self.next_tx_ms)):
            raise ValueError("inconsistent timing or size")


def windows():
    with WINDOWS.open(encoding="utf-8", newline="") as f:
        return [Window(**{key: int(value or 0) for key, value in row.items() if key != "office_tx"})
                for row in csv.DictReader(f)]


def sample(pos, marker):
    words = (SIZES[pos-1] - 5) // 2
    body = bytes((1, 3, 2 * words)) + struct.pack(">H", marker) * words
    return body + struct.pack("<H", crc16(body))


def frame_trial(w, source, *, unique=False, corrupt=False):
    """The source position is only used to generate the synthetic input."""
    reader = ReadStream()
    reader.request(query(w.position), 0)
    reader.reply(b'\x00', w.first_ms)
    body = sample(source, 1000)
    if corrupt:
        body = body[:-1] + bytes([body[-1] ^ 1])
    try:
        packet = reader.reply(body, w.payload_ms)
    except Rejected:
        return False
    return packet is not None and (not unique or SIZES.count(len(packet)) == 1)


def old_after_retry(w, seconds, old_pos, delay_ms, *, reply_ms=NORMAL_MS):
    """Delay is measured from rejection. The old channel closes at rejection.

    If a late frame arrives while disconnected we assume it is dropped. There
    must be a new read outstanding to mistake a duplicate for a fresh answer.
    """
    if seconds not in (3, 10) or not 0 <= delay_ms or not 0 < reply_ms < 5000:
        raise ValueError("schedule")
    new_at = w.payload_ms + 1000 * seconds
    old_at = w.payload_ms + delay_ms
    receiver = ReadStream()
    receiver.request(query(1), new_at)
    if new_at <= old_at < new_at + reply_ms:
        try:
            result = receiver.reply(sample(old_pos, 1000), old_at)
        except Rejected:
            return "stale_rejected"
        return "stale_accepted" if result is not None else "unknown"
    return "fresh" if receiver.reply(sample(1, 3000), new_at + reply_ms) else "unknown"


def replay(w, seconds, fault="fresh", *, extra=None, normal_ms=NORMAL_MS):
    """Maximum wait for the counter, including the offset before the fault.

    extra=None isolates the leading zero. Otherwise a later single byte at
    its recorded offset can also affect a subsequent read. Its true value
    was not recorded. Time ticks in ms. Model restarts at group 1 after
    rejection and does not retry an individual command or forward writes.
    """
    if seconds not in (3, 10) or fault not in ("fresh", "crc", "silence"):
        raise ValueError("trial")
    if extra is not None and (type(extra) is not int or not 0 <= extra <= 255):
        raise ValueError("single byte")
    if (fault == "silence" and extra is not None) or not 0 < normal_ms < 5000:
        raise ValueError("test data")
    tail = w.extra_ms if extra is not None else 0
    receiver = ReadStream()
    prev = -w.before_ms
    gaps = []
    now = 0
    pos = w.position
    for step in range(72):
        try:
            # Unsolicited bytes in an idle gap are rejected by the filter.
            if tail and tail < now:
                at, tail = tail, 0
                now = at
                receiver.reply(bytes([extra]), now)
            receiver.request(query(pos), now)
            data = sample(pos, 3000 + step)
            if step == 0:
                receiver.reply(b'\x00', w.first_ms)
                if fault == "silence":
                    now = 5000
                    receiver.tick(now)
                now = w.payload_ms
                if fault == "crc":
                    data = data[:-1] + bytes([data[-1] ^ 1])
            else:
                end = now + normal_ms
                if tail and tail <= end:
                    now, tail = tail, 0
                    receiver.reply(bytes([extra]), now)
                now = end
            if receiver.reply(data, now) != data:
                raise AssertionError("incomplete synthetic response")
        except Rejected:
            now += 1000 * seconds
            # No pending request or socket while disconnected.
            if tail and tail < now:
                tail = 0
            receiver = ReadStream()
            pos = 1
            continue
        if pos == COUNTER:
            gaps.append(now - prev)
            prev = now
            if not tail:
                return max(gaps)
        if pos == 18:
            now += PAUSE_MS
        pos = pos % 18 + 1
    raise AssertionError("counter did not return")
