"""Stand-only calendar diagnostic for an in-memory Gateway exchange.

No socket, launcher, clock adjustment, polling loop or publication. The
fixture provides an independently checked route and a finite input window.
A calendar match is never evidence of freshness or coherent RTC capture.
"""
from dataclasses import dataclass
from datetime import datetime
from struct import Struct
from typing import Protocol

from .drain_trials import framed
from .pressure_retry import Lengths
from .station_rtc import calendar
from .zero_stream import ReadStream, Rejected


_QUERY = framed(Struct(">BBHH").pack(1, 3, 4128, 7))
_WORDS = Struct(">7H")
_SIZE = _WORDS.size + 5


@dataclass(frozen=True)
class Format:
    """Independent lab convention. ISO weekday of code zero, Monday=1."""
    encoding: str
    zero_iso: int

    def __post_init__(self):
        if (self.encoding not in ("binary", "bcd") or
                type(self.zero_iso) is not int or not 1 <= self.zero_iso <= 7):
            raise Rejected("calendar convention")


@dataclass(frozen=True)
class Candidate:
    stamp: datetime  # naive local calendar, assumed 2000..2099
    convention: Format


@dataclass(frozen=True)
class Observation:
    elapsed_ms: int
    words: tuple[int, ...]
    candidates: tuple[Candidate, ...]
    weekday_checked: bool
    # Never use these words to establish their own freshness.
    freshness: str = "unknown"


def _candidate(words, encoding):
    if encoding == "bcd":
        if any(v > 0x99 or (v & 15) > 9 for v in words):
            raise Rejected("invalid BCD")
        words = tuple(10*(v >> 4) + (v & 15) for v in words)
    stamp = calendar(words[:6])
    # When the convention is unknown this is only the zero day the
    # observed code WOULD require. Never use it to check this same sample.
    zero_iso = (stamp.weekday() - words[6]) % 7 + 1
    return Candidate(stamp, Format(encoding, zero_iso))


def interpret(words, convention=None):
    """Return all remaining hypotheses unless a known convention is supplied."""
    if len(words) != 7 or any(type(v) is not int or not 0 <= v <= 255 for v in words):
        raise Rejected("calendar words")
    if words[6] > 6:
        raise Rejected("weekday range")
    if convention is not None:
        if not isinstance(convention, Format):
            raise Rejected("calendar convention")
        sample = _candidate(words, convention.encoding)
        if sample.convention != convention:
            raise Rejected("weekday mismatch")
        return (sample,)
    choices = []
    for encoding in ("binary", "bcd"):
        try:
            choices.append(_candidate(words, encoding))
        except Rejected:
            continue
    if not choices:
        raise Rejected("invalid in both encodings")
    return tuple(choices)


class StandLease:
    """A new token for each uninterrupted, simulator-confirmed Stand session."""


class LabGateway(Protocol):
    def stand_lease(self) -> StandLease | None:
        """Same opaque object only while the verified Stand route, owner,
        mapping and clean frame boundary remain valid. Latch any loss."""
        ...

    def exchange(self, query: bytes):
        """Yield (elapsed_ms, bytes) through the end of the whole lab window."""
        ...


class Diagnostic:
    """One attempt per instance. The caller retains history across sessions."""
    def __init__(self, possible_old, convention=None):
        self._history = Lengths(possible_old).used
        if convention is not None and not isinstance(convention, Format):
            raise Rejected("calendar convention")
        self._format = convention
        self._attempted = False

    @property
    def history(self):
        return self._history

    def read_once(self, gateway: LabGateway) -> Observation:
        if self._attempted or _SIZE in self._history:
            raise Rejected("repeat or ambiguous history")
        self._attempted = True
        lease = gateway.stand_lease()
        if type(lease) is not StandLease:
            raise Rejected("stand unavailable")
        self._history = self._history | {_SIZE}  # includes lost attempts
        stream = ReadStream()
        query = stream.request(_QUERY, 0)
        result = None
        received = 0
        for elapsed, chunk in gateway.exchange(query):
            if gateway.stand_lease() is not lease:
                raise Rejected("stand changed")
            frame = stream.reply(chunk, elapsed)
            received += len(chunk)
            if frame is not None:
                if received != len(frame):
                    raise Rejected("unexpected prefix")
                if frame[1] == 0x83:
                    raise Rejected("Modbus exception")
                result = (elapsed, frame)
        if gateway.stand_lease() is not lease:
            raise Rejected("stand changed")
        if result is None:
            raise Rejected("incomplete")
        elapsed, frame = result
        words = _WORDS.unpack(frame[3:-2])
        return Observation(elapsed, words, interpret(words, self._format),
                           self._format is not None)
