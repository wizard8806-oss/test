"""RTC experiments on synthetic FC03 responses only. No target address or I/O.

Inputs are decoded calendar fields, not an assumption about native BIN/BCD.
An independent clock bound, coherent capture and a known boot are prerequisites.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from struct import Struct

from .drain_trials import framed, request
from .zero_stream import ReadStream, Rejected

COMPACT, LONG = 0xb7, 0xb8  # separate, incompatible lab layouts
BASE = 0xa6
UNKNOWN_HZ = 8191


def calendar(fields):
    """Decoded R4128..R4133 in order. Century is an explicit lab assumption."""
    if len(fields) != 6 or any(type(v) is not int for v in fields):
        raise Rejected("calendar")
    sec, minute, hour, day, month, year = fields
    if not 0 <= year <= 99:
        raise Rejected("century")
    try:
        return datetime(2000 + year, month, day, hour, minute, sec)
    except ValueError as error:
        raise Rejected("calendar") from error


def capture(first, second, *, status_before, status_after):
    """Reject a transition. Equal reads alone cannot prove an atomic capture."""
    # M1952 (setting), M1953 (adjust), M1954 (present), M1955 (set error).
    if status_before != (0, 0, 1, 0) or status_after != status_before or first != second:
        raise Rejected("clock unavailable or moving")
    return calendar(first)


def encode(base, stamp, *, compact):
    """Use a checked 28-word station fixture. Order is high word first."""
    if (len(base) != 28 or base[2] & 255 != BASE or base[:2] != base[-2:]
            or base[1] & 1 or stamp.tzinfo is not None or stamp.microsecond
            or not 2000 <= stamp.year < 2100):
        raise Rejected("source")
    w = list(base)
    w[2] = (w[2] & 0xff00) | (COMPACT if compact else LONG)
    if not compact:
        w[26:26] = (stamp.second, stamp.minute, stamp.hour, stamp.day,
                    stamp.month, stamp.year - 2000)
    else:
        pressure, flags, lo, hi = w[4:8]
        if pressure > 2047 or flags > 32767 or hi > 255:
            raise Rejected("out of range")
        # Preserve all valid display values. Only invalid frequency pairs
        # collapse to an explicit unknown code, never to a measured zero.
        codes = []
        for i, raw in enumerate(w[8:12]):
            q = (flags >> (7 + 2*i)) & 3
            valid = (q == 1 and raw == 0) or (q == 2 and 1 <= raw <= 5990)
            codes.append(raw if valid else UNKNOWN_HZ)
        low = sum((value & 4095) << (12*i) for i, value in enumerate(codes))
        high = sum((value >> 12) << (12+i) for i, value in enumerate(codes))
        w[4] = pressure | ((flags & 7) << 11) | ((stamp.second & 1) << 14) | 0x8000
        w[5] = lo
        w[6] = hi | (((flags >> 3) & 15) << 8) | high
        w[7:10] = [(low >> shift) & 65535 for shift in (32, 16, 0)]
        w[10] = ((stamp.year - 2000) << 9) | (stamp.month << 5) | stamp.day
        w[11] = (stamp.hour << 11) | (stamp.minute << 5) | (stamp.second >> 1)
    return framed(bytes((1, 3, 2*len(w))) + Struct(f">{len(w)}H").pack(*w))


@dataclass(frozen=True)
class Sample:
    words: tuple
    stamp: datetime

    @property
    def revision(self):
        return self.words[0] << 16 | self.words[1]


def decode(*chunks, compact):
    """Require the exact lab format, whole frame, CRC and matching commit words."""
    n = 28 if compact else 34
    reader = ReadStream()
    reader.request(request(5 + 2*n), 0)
    reply = None
    for part in chunks:
        reply = reader.reply(part, 1)
    if reply is None or reply[1] != 3:
        raise Rejected("incomplete or exception")
    w = list(Struct(f">{n}H").unpack(reply[3:-2]))
    if (w[:2] != w[-2:] or w[1] & 1 or w[2] & 255 != (COMPACT if compact else LONG)):
        raise Rejected("format or commit")
    if not compact:
        stamp = calendar(w[26:32])
        del w[26:32]
    else:
        a, high, date, clock = w[4], w[6], w[10], w[11]
        if not a & 0x8000:
            raise Rejected("clock unavailable")
        stamp = calendar(((clock & 31)*2 + ((a >> 14) & 1), (clock >> 5) & 63,
                          clock >> 11, date & 31, (date >> 5) & 15, date >> 9))
        flags = ((a >> 11) & 7) | (((high >> 8) & 15) << 3)
        low = (w[7] << 32) | (w[8] << 16) | w[9]
        w[4], w[6], w[7] = a & 2047, w[5], high & 255
        for i in range(4):
            code = ((low >> (12*i)) & 4095) | (((high >> (12+i)) & 1) << 12)
            if code > 5990 and code != UNKNOWN_HZ:
                raise Rejected("reserved frequency")
            q = 0 if code == UNKNOWN_HZ else 1 if code == 0 else 2
            flags |= q << (7 + 2*i)
            w[8+i] = code
        w[5] = flags
    w[2] = (w[2] & 0xff00) | BASE  # internal normalized fields, never a wire format
    return Sample(tuple(w), stamp)


def millis(stamp, zone_minutes):
    if type(zone_minutes) is not int or not -1439 <= zone_minutes <= 1439:
        raise Rejected("unknown UTC offset")
    zone = timezone(timedelta(minutes=zone_minutes))
    return int(stamp.replace(tzinfo=zone).timestamp()) * 1000


@dataclass(frozen=True)
class Trust:
    """Independent lab reference tied to one uninterrupted clock epoch.

    effective_ms is reference UTC at mono_ms plus the measured PLC clock
    offset. The trusted bound includes calibration, capture and both clocks.
    Never derive these inputs from the data reply itself.
    """
    boot: int
    zone_minutes: int
    effective_ms: int
    mono_ms: int
    uncertainty_ms: int
    drift_ppm: int
    lifetime_ms: int
    limit_ms: int = 3000

    def age(self, sample, now):
        if any(type(value) is not int for value in
               (now, self.mono_ms, self.effective_ms, self.uncertainty_ms, self.drift_ppm,
                self.lifetime_ms, self.limit_ms)):
            raise Rejected("incomplete calibration")
        elapsed = now - self.mono_ms
        if (self.boot != sample.words[3] or not 0 <= elapsed < self.lifetime_ms
                or self.uncertainty_ms < 0 or self.drift_ppm < 0):
            raise Rejected("clock trust")
        bound = self.uncertainty_ms + (elapsed*self.drift_ppm + 999999)//1000000
        difference = self.effective_ms + elapsed - millis(sample.stamp, self.zone_minutes)
        # The model timestamps at the beginning of a whole second (floor).
        upper = difference + bound
        if upper < 0 or upper >= self.limit_ms or bound >= self.limit_ms:
            raise Rejected("future or possibly late")
        return max(0, difference - bound - 999), upper


def admit(sample, previous, *, trust, now):
    """Lab freshness check only. Return the age interval and pressure or None.

    Previous is an accepted image in this same uninterrupted reference epoch.
    The caller invalidates trust on adjustment, loss of calibration or reset.
    """
    if trust is None or previous is None or previous.words[3] != sample.words[3]:
        raise Rejected("untrusted start")
    if not 0 < ((sample.revision - previous.revision) & 0xffffffff) < 0x80000000:
        raise Rejected("order")
    # Conservative for this experiment. A second good publication within
    # the same calendar second is withheld too.
    if sample.stamp <= previous.stamp:
        raise Rejected("clock not advancing")
    age = trust.age(sample, now)
    w = sample.words
    quality = w[5] & 1 and ((w[5] >> 1) & 3) in (1, 2) and w[4] <= 1600
    # The sensor age in tenths of a second is also rounded down.
    pressure_ok = quality and age[1] + (w[2] >> 8)*100 + 99 < 3000
    return age, w[4] if pressure_ok else None
