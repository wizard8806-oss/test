"""Offline FC03 pressure retry experiment. No transport, queries or publication.

The caller supplies an entire artificial observation window, including its
trusted starting boundary. Neither boundary nor history is inferred from RTU.
A successful result identifies only the pressure fields in this experiment.
"""
from dataclasses import dataclass
import struct

from .zero_stream import Rejected, valid_crc


# All ranges end at R2308. Prefer 19 over 21 (the latter also occurs in the
# historical split plan). Each shortened range omits at least the mode word.
START = {23: 2300, 19: 2302, 21: 2301}


@dataclass(frozen=True)
class Pressure:
    centibar: int
    source: int
    received_ms: int


class Lengths:
    """All possibly outstanding normal frame sizes, shared across connections."""

    def __init__(self, possible_old):
        if possible_old is None:
            raise Rejected("unknown history")
        self.used = frozenset(possible_old)
        if any(type(n) is not int or not 7 <= n <= 255 or n % 2 == 0 for n in self.used):
            raise Rejected("invalid history")

    def reserve(self, *, aligned):
        if aligned is not True:
            raise Rejected("unknown frame boundary")
        previous = self.used
        for size in START:
            if size not in previous:
                self.used = previous | {size}  # Spend before the attempt, including a loss.
                return size, previous
        raise Rejected("no unused length")


def observe(chunks, *, size, previous, aligned):
    """Validate whole frames. Never scan the middle of a suspect frame.

    chunks is a finite fixture of (ms from retry, bytes). Its end is supplied
    by the simulation, not by a TCP read boundary or a silence timer.
    """
    previous = Lengths(previous).used
    if aligned is not True or type(size) is not int or size not in START or size in previous:
        raise Rejected("ambiguous")
    buffer = bytearray()
    discarded = set()
    candidate = None
    prefix_ms = None
    last = 0
    for now, part in chunks:
        if type(now) is not int or not last <= now < 5000:
            raise Rejected("deadline or clock")
        last = now
        if not isinstance(part, bytes) or not part:
            raise Rejected("invalid chunk")
        buffer.extend(part)
        while buffer:
            offset = int(buffer[0] == 0)
            if offset:
                if prefix_ms is None:
                    prefix_ms = now
                if now - prefix_ms > 1500:
                    raise Rejected("zero timeout")
            if len(buffer) < offset + 3:
                break
            unit, function, count = buffer[offset:offset+3]
            if unit != 1 or function != 3 or not 2 <= count <= 250 or count % 2:
                raise Rejected("invalid response header")
            length = count + 5
            if length != size and length not in previous:
                raise Rejected("unexpected length")
            end = offset + length
            if len(buffer) < end:
                break
            frame = bytes(buffer[offset:end])
            if not valid_crc(frame):
                raise Rejected("CRC")
            del buffer[:end]
            prefix_ms = None
            if length != size:
                if length in discarded:
                    raise Rejected("duplicate old frame")
                discarded.add(length)
                continue
            if candidate is not None:
                raise Rejected("duplicate candidate")
            words = struct.unpack(f">{count // 2}H", frame[3:-2])
            regs = dict(enumerate(words, START[size]))
            if regs[2302] > 1600 or regs[2303] != 1 or regs[2308] not in (1, 2):
                raise Rejected("pressure quality")
            candidate = Pressure(regs[2302], regs[2308], now)
    if buffer or candidate is None:
        raise Rejected("incomplete or missing")
    return candidate
