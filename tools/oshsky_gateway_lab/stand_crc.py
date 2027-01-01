"""Offline one-FC03 experiment. No I/O, autodetection or profile fallback.

Use the selected source checksum only for a coherent immutable publication.
The outer RTU CRC covers the response as read, which might already be mixed.
Neither checksum confirms the route, age or time of physical conversion.
"""
from enum import Enum
from struct import Struct, pack
from zlib import crc32

from . import stand_joint
from .drain_trials import framed
from .zero_stream import Rejected, crc16, valid_crc

WORDS = Struct(">80H")
HEADER = bytes((1, 3, WORDS.size))
SIZE = WORDS.size + 5


class Profile(Enum):
    CRC32 = "software"
    CRC16 = "lab"


def _trailer(body, profile):
    if profile is Profile.CRC32:
        return pack(">I", crc32(body))
    if profile is Profile.CRC16:
        # SoftFBs observation for the saved BDIST + CRC16 pair. In terms
        # of the response bytes, the two *words* contain the low byte of
        # CRC16/Modbus first and the high byte second, zero-extended.
        checksum = crc16(body)
        return pack(">HH", checksum & 255, checksum >> 8)
    raise Rejected("source format")


def publish(row, profile):
    """Generate the 80-word memory image as it would appear on the wire."""
    body = stand_joint.WORDS.pack(*row)
    return body + _trailer(body, profile)


def reply(payload):
    """Model a transport which does not know the source checksum."""
    if type(payload) is not bytes or len(payload) != WORDS.size:
        raise Rejected("payload")
    return framed(HEADER + payload)


def checked(frame, profile):
    if (type(frame) is not bytes or len(frame) != SIZE or frame[:3] != HEADER
            or not valid_crc(frame)):
        raise Rejected("transport")
    body, check = frame[3:-6], frame[-6:-2]
    if _trailer(body, profile) != check:
        raise Rejected("source "+profile.name)
    # Adapt the already validated, unmodified bytes to the existing decoder.
    return framed(stand_joint.HEADER + body)


def receive(current, previous, *, profile, convention, trust, now):
    """Require a verified earlier capture and independent time calibration."""
    return stand_joint.receive(checked(current, profile), checked(previous, profile),
                               convention=convention, trust=trust, now=now)
