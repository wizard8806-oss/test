"""In-memory RTU/FC03 experiment for one simulated connection, no I/O.

All times are monotonic milliseconds from the same virtual clock. A caller
also drives tick() during silence. A rejected stream is never reused.
"""
import struct


class Rejected(ValueError):
    """The experiment cannot safely pair further bytes on this stream."""


def crc16(frame):
    value = 0xffff
    for byte in frame:
        value ^= byte
        for _ in range(8):
            value = (value >> 1) ^ (0xa001 if value & 1 else 0)
    return value


def valid_crc(frame):
    # A complete RTU frame, including the two CRC bytes, has zero residue.
    return crc16(frame) == 0


class ReadStream:
    """One outstanding read. No retry, search inside payloads or cached reply."""

    def __init__(self):
        self.closed = False
        self._now = 0
        self._reset()

    def _reset(self):
        self._deadline = None
        self._expected = None
        self._buffer = bytearray()

    def retire(self):
        """Invalidate this connection before discarding unread transport data."""
        self.closed = True
        self._reset()

    def _reject(self, reason):
        self.retire()
        raise Rejected(reason)

    def tick(self, now):
        if self.closed:
            raise Rejected("closed")
        if type(now) is not int or now < self._now:
            self._reject("clock")
        self._now = now
        if self._deadline is not None and now >= self._deadline:
            self._reject("timeout")

    def _append(self, chunk, limit):
        if not isinstance(chunk, (bytes, bytearray)) or not chunk:
            self._reject("closed or invalid input")
        if len(self._buffer) + len(chunk) > limit:
            self._reject("excess bytes")
        self._buffer.extend(chunk)

    def request(self, chunk, now):
        """Return the unmodified simulated query once, only after validation."""
        self.tick(now)
        if self._expected is not None:
            self._reject("overlapping requests")
        if self._deadline is None:
            self._deadline = now + 5000
        self._append(chunk, 8)
        if len(self._buffer) < 8:
            return None
        query = bytes(self._buffer)
        unit, function, start, words = struct.unpack_from(">BBHH", query)
        if (unit != 1 or function != 3 or not 1 <= words <= 125 or
                start + words > 65536 or not valid_crc(query)):
            self._reject("invalid read")
        self._buffer.clear()
        self._expected = 2 * words
        return query

    def reply(self, chunk, now):
        """Withhold every fragment until one complete response or exception."""
        self.tick(now)
        if self._expected is None:
            self._reject("unsolicited reply")
        self._append(chunk, self._expected + 6)
        buf = self._buffer
        offset = 1 if buf[0] == 0 else 0
        size = len(buf) - offset
        if size and buf[offset] != 1:
            self._reject("unit")
        if size < 2:
            return None
        function = buf[offset + 1]
        if function == 3:
            if size >= 3 and buf[offset + 2] != self._expected:
                self._reject("byte count")
            length = self._expected + 5
        elif function == 0x83:
            # Preserve the exception on the wire, never present it as data.
            length = 5
        else:
            self._reject("function")
        if size < length:
            return None
        if size != length:
            self._reject("trailing bytes")
        frame = bytes(buf[offset:])
        if not valid_crc(frame):
            self._reject("CRC")
        self._reset()
        return frame
