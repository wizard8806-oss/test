"""Offline, single-use FC03 shapes for a four-read diagnostic sample.

This model never sends requests or routes a sample into an OPC tag. It requires
an explicit set of *all* potentially delayed answer lengths. Nothing here can
infer such a set from a socket, the latest read, or a regular polling profile.
"""
from dataclasses import dataclass
import struct

from .drain import FirstReply
from .zero_stream import Rejected, crc16


ROLES = ("counter", "pressure", "drive", "counter")
# Each span is a prefix of an already modelled group. Only synthetic offsets
# are used in the fixture. No wider access to the original group is required.
SHAPES = {"counter": (27, 29, 31, 33, 35), "pressure": (19, 21),
          "drive": (29, 31, 33, 35)}
OFFSETS = {"counter": 6100, "pressure": 6200, "drive": 6300}
MAX_SAMPLE_MS = 5000


def query(role, size):
    if size not in SHAPES[role]:
        raise Rejected("shape")
    body = struct.pack(">BBHH", 1, 3, OFFSETS[role], (size - 5) // 2)
    return body + struct.pack("<H", crc16(body))


@dataclass(frozen=True)
class Sample:
    before: int
    pressure_x100: int
    frequency_x10: int
    mirror: int
    after: int


def decode(frames, elapsed_ms):
    """Check fields only after four independently admitted normal replies."""
    a, pressure, drive, b = [struct.unpack(">" + "H" * (f[2] // 2), f[3:-2])
                             for f in frames]
    if a[10] != 1 or b[10] != 1 or drive[9] != 27401:
        raise Rejected("version")
    if pressure[3] != 1:
        raise Rejected("pressure quality")
    if drive[11] != (2 if drive[1] else 1):
        raise Rejected("drive quality")
    # The counter is a 16-bit one-second tick. Unknown phase allows a tick
    # in the first partial second. A frozen or backward counter is not proof.
    delta = (b[0] - a[0]) % 65536
    if not 1 <= delta <= (elapsed_ms + 999) // 1000:
        raise Rejected("counter")
    if (drive[8] - a[0]) % 65536 > delta:
        raise Rejected("mirror")
    return Sample(a[0], pressure[2], drive[1], drive[8], b[0])


class History:
    """One lab history across connection changes. Never release a spent length."""
    def __init__(self, possible_old):
        if possible_old is None:
            raise Rejected("unknown history")
        self._seen = frozenset(possible_old)
        if not self._seen or any(type(s) is not int or not 7 <= s <= 255 or s % 2 == 0
                                 for s in self._seen):
            raise Rejected("unknown history")
        self._active = None

    @property
    def seen(self):
        return self._seen

    def begin(self):
        if self._active is not None:
            raise Rejected("overlap")
        plan = []
        for role in ROLES:
            size = next((s for s in SHAPES[role] if s not in self._seen and s not in plan), None)
            if size is None:
                raise Rejected("exhausted")
            plan.append(size)
        self._active = Attempt(self, tuple(plan))
        return self._active


class Attempt:
    """No partial results. Call retire on a lost connection before a new attempt."""
    def __init__(self, history, plan):
        self.history, self.plan = history, plan
        self._frames = []
        self._pending = None
        self._start = self._last = None

    def retire(self):
        if self._pending is not None:
            self._pending.retire()
        self._pending = None
        self._frames.clear()
        if self.history._active is self:
            self.history._active = None

    def _check(self, at):
        if self.history._active is not self:
            raise Rejected("retired")
        if (type(at) is not int or at < 0 or
                (self._last is not None and at < self._last)):
            self.retire()
            raise Rejected("clock")
        if self._start is not None and at - self._start >= MAX_SAMPLE_MS:
            self.retire()
            raise Rejected("sample timeout")
        self._last = at

    def issue(self, at, *, recovery=None):
        self._check(at)
        if self._pending is not None:
            self.retire()
            raise Rejected("overlap")
        index = len(self._frames)
        size = self.plan[index]
        request = query(ROLES[index], size)
        prior = self.history.seen
        # Spend before handing the request to the adapter. Failed sends,
        # lost replies and discarded attempts must consume the length too.
        self.history._seen = prior | {size}
        try:
            if index == 0:
                self._start = at
                if recovery is None:
                    raise Rejected("missing recovery")
                self._pending = recovery.first(request, at, possible_old=prior)
            else:
                self._pending = FirstReply(request, at, possible_old=prior)
        except Rejected:
            self.retire()
            raise
        return request

    @property
    def deadline(self):
        if self._pending is None:
            raise Rejected("no request")
        return min(self._pending.deadline + 1, self._start + MAX_SAMPLE_MS)

    @property
    def waiting(self):
        return self._pending is not None

    def advance(self, at, chunk=None):
        self._check(at)
        if self._pending is None:
            self.retire()
            raise Rejected("unsolicited")
        window = self._pending
        window.advance(at, chunk)
        if window.state in ("reading", "holding"):
            return None
        if window.result is None:
            reason = window.state
            self.retire()
            raise Rejected(reason)
        self._frames.append(window.result)
        self._pending = None
        if len(self._frames) == len(ROLES):
            try:
                return decode(self._frames, at - self._start)
            finally:
                self.retire()
        return None
