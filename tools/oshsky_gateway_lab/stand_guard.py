"""Offline Port 4 model. No driver, sockets, device discovery or writing.

Model contract: one ordered writer publishes BEGIN, 78 words, END. The
two scalar markers are individually atomic. The FC03 operations execute
in order, one at a time, in the same uninterrupted session. No stale
responses, alternate writers, restarts or 16-bit marker reuse in a read.
A simulated address and a correct RTU CRC do not prove these properties.
"""
from dataclasses import dataclass
from struct import pack, unpack_from

from . import stand_joint
from .drain_trials import framed
from .zero_stream import Rejected, valid_crc


# Standard R mapping assumed for these fixtures only. Different lengths
# distinguish the phases, not an earlier request of the same phase.
READS = ((3078, 1), (3000, 78), (3078, 2))
MAX_WINDOW_MS = 3000


def _markers(frame, size):
    if (type(frame) is not bytes or len(frame) != 5+size*2
            or frame[:3] != bytes((1, 3, size*2)) or not valid_crc(frame)):
        raise Rejected("marker reply")
    return unpack_from(f">{size}H", frame, 3)


@dataclass(frozen=True)
class Capture:
    """Three simulated responses in request order with monotonic bounds."""
    before: bytes
    body: bytes
    after: bytes
    start: int
    finish: int

    def checked(self, convention):
        if (type(self.start) is not int or type(self.finish) is not int or self.start < 0
                or not 0 < self.finish-self.start < MAX_WINDOW_MS):
            raise Rejected("read window")
        if type(self.body) is not bytes:
            raise Rejected("immutable image required")
        committed, = _markers(self.before, 1)
        completed, begun = _markers(self.after, 2)
        if committed != completed or committed != begun:
            raise Rejected("publication overlapped read")
        image = stand_joint.decode(self.body, convention=convention)
        if image.words[0] != committed:
            raise Rejected("wrong publication")
        return image


def receive(current, previous, *, convention, trust, now):
    """Use only a verified reference. Re-anchor on any session or epoch change."""
    if (type(previous) is not Capture or type(current) is not Capture or type(now) is not int):
        raise Rejected("capture")
    previous.checked(convention)
    current.checked(convention)
    if previous.finish > current.start or current.finish > now:
        raise Rejected("out of order")
    return stand_joint.receive(current.body, previous.body, convention=convention,
                               trust=trust, now=now)


def synthetic(before, words, end, begin, *, start, finish):
    """Emulate the observed values, including mixed reads. CRC is on the result."""
    return Capture(framed(pack(">BBBH", 1, 3, 2, before)), stand_joint.wire(words),
                   framed(pack(">BBBHH", 1, 3, 4, end, begin)), start, finish)
