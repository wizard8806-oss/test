"""Two memory-only FC03 readers on a single simulated MAIN session.

No real login, network, Gateway, OPC or equipment mode. The simulated peer
supplies a trusted route reference and per-reply evidence outside the bytes.
Neither is inferred from a CRC, the device number or the order of arrival.
"""
from collections import Counter
from dataclasses import dataclass
import json
import struct
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET

from check_oshsky_pressure_pair import MemoryRTU, frame
from oshsky_main_list_lab import ListClient, MemoryMain, device_rows
from oshsky_pair_reserve_lab import OSH, STAND, ROUTES, PRESSURE, Pair, Link, Pending
from oshsky_reserve import DEADLINE_MS, PLAN, Transient, Unsafe

# Independently known fixture. No real group, station identifiers or ports.
REFERENCE = {OSH: (11, "0" * 14 + "1", 101), STAND: (12, "2" * 15, 102)}
SPARES = ((13, "3" * 15, 103), (14, "4" * 15, 104))
CHANNEL = "LAB-PRIMARY"
READS = {frame(struct.pack(">BBHH", 1, 3, *block)): block for block in PLAN}


def listing(*, with_spares=True):
    root = ET.Element("deviceList")
    roster = tuple(REFERENCE.values()) + (SPARES if with_spares else ())
    for number, imei, port in roster:
        node = ET.SubElement(root, "devices")
        for name, value in (("id", number), ("imei", imei), ("externalPort", port),
                            ("type", CHANNEL), ("enabled", "true")):
            ET.SubElement(node, name).text = str(value)
    return ET.tostring(root)


def routes(payload):
    rows = device_rows(payload)
    if len(rows) not in (len(ROUTES), len(ROUTES) + len(SPARES)):
        raise Unsafe("unexpected_group")
    if len(rows) > len(ROUTES):
        for number, imei, port in SPARES:
            if dict(id=number, imei=imei, port=port, enabled=True, reported_type=CHANNEL) not in rows:
                raise Unsafe("unexpected_group")
    mapping = {}
    for route, (number, imei, port) in REFERENCE.items():
        expected = dict(id=number, imei=imei, port=port, enabled=True, reported_type=CHANNEL)
        if rows.count(expected) != 1:
            raise Unsafe("unconfirmed_route")
        mapping[route] = number
    return mapping


def _outer_crc(data):
    value = 0
    for byte in data:
        value ^= byte
        for _ in range(8):
            value = (value >> 1) ^ (0xA001 if value & 1 else 0)
    return struct.pack("<H", value)


def envelope(number, data):
    """One artificial RAW message, using the project's M2M24 fixture format."""
    body = struct.pack("<qH", number, 0) + data
    escaped = bytearray([171])
    for value in body + _outer_crc(body):
        if value in (171, 205, 239):
            escaped.extend((239, value ^ 255))
        else:
            escaped.append(value)
    escaped.append(205)
    return bytes(escaped)


def unpack(wire):
    """Decode exactly one bounded exercise frame. No partial or trailing input."""
    if not 14 <= len(wire) <= 512 or wire[0] != 171 or wire[-1] != 205:
        raise Transient("outer_frame")
    body = bytearray()
    escaped = False
    for b in wire[1:-1]:
        if escaped:
            if b ^ 255 not in (171, 205, 239):
                raise Transient("outer_escape")
            body.append(b ^ 255)
            escaped = False
        elif b == 239:
            escaped = True
        elif b in (171, 205):
            raise Transient("outer_frame")
        else:
            body.append(b)
    if escaped or len(body) < 12 or _outer_crc(body[:-2]) != body[-2:]:
        raise Transient("outer_crc")
    number, command = struct.unpack_from("<qH", body)
    if command != 0 or number <= 0:
        raise Unsafe("unexpected_message")
    return number, bytes(body[10:-2])


def split_frames(chunks):
    """Finite exercise burst. Delimiters inside a frame must be escaped."""
    partial = bytearray()
    for chunk in chunks:
        for b in chunk:
            if (b == 171) != (not partial) or len(partial) >= 512:
                raise Unsafe("lost_boundary")
            partial.append(b)
            if b == 205:
                yield bytes(partial)
                partial.clear()
    if partial:
        raise Unsafe("incomplete_burst")


@dataclass(frozen=True)
class Answer:
    wire: bytes
    # Simulator-only origin. Never encoded, never manufactured on receipt.
    origin: object


class DirectPending(Pending):
    def issue(self):
        lab = self.lab
        lab.check(self.session)
        if self.sent or self.block not in PLAN:
            raise Unsafe("forbidden")
        if type(lab.latency) is not int or lab.latency < 0:
            raise Unsafe("latency")
        self.when = lab.now()
        self.request = frame(struct.pack(">BBHH", 1, 3, *self.block))
        self.failure = lab.fault
        self.answer = lab.bus.exchange(lab.route, self.request, self.attempt, self.failure)
        delay = DEADLINE_MS if self.failure == "timeout" else lab.latency
        self.ready = self.when + min(delay, DEADLINE_MS)
        self._original = self.answer
        self.delivered = False
        self.arrival = None

    def decode(self):
        self.lab.check(self.session)
        if self.lab.now() - self.when >= DEADLINE_MS:
            raise TimeoutError
        if not self.delivered:
            self.lab.bus.dispatch()
        if self.arrival is None:
            raise Transient("invalid_envelope")
        answer, body = self.arrival
        if answer != self._original or answer.origin is not self.attempt:
            raise Transient("ambiguous")
        self.data, self.origin = body, answer.origin
        # Pending replays these bytes through the ordinary FC03 parser. Its
        # send hook only compares the original request. No second transmission.
        self._issued = body, self.origin
        return super().decode()


class DirectLink(Link):
    def stream(self, session, address, count, attempt):
        self.check(session)
        self.exchange = DirectPending(self, session, address, count, attempt)
        return self.exchange


class DirectPair(Pair):
    """One group, separate per-device timers. Remapping requires a new run."""
    link_type = DirectLink

    def __init__(self, main, directory, payload, *, tagged=False):
        super().__init__(tagged=tagged)
        self.group = main
        self.client = ListClient(main, directory)
        self.sent = Counter()
        self.bursts = Counter()
        self.mapping = {}
        for link in self.links.values():
            link.bus = self
        try:
            self.path = self.client.receive(payload)
            self.mapping = routes(payload)
        except (Unsafe, ValueError, OSError, ET.ParseError):
            self._halt("unconfirmed_list")

    def _halt(self, reason):
        super()._halt(reason)
        if self.group.owner == self.client.session:
            self.group.disconnect()

    def _guard(self):
        if self.reason:
            return False
        if (not self.main or self.group.owner != self.client.session
                or self.client.sequence != 1 or not self.client.matches_last_receipt(self.path)
                or self.mapping != {r: v[0] for r, v in REFERENCE.items()}):
            self._halt("main_changed")
            return False
        return super()._guard()

    def dispatch(self):
        """Simultaneous replies share one burst in reverse order. Route by ID.

        The fixture separately retains origin for each emitted envelope. An
        ordinary stream provides no such evidence, even on a single connection.
        """
        due = {}
        for route, reader in self.readers.items():
            slot = reader.pending
            if (slot is not None and not slot.delivered and slot.ready == self.now
                    and self.now - slot.when < DEADLINE_MS):
                due[self.mapping[route]] = slot
        answers = [slot.answer for slot in reversed(due.values())]
        self.bursts[len(answers)] += 1
        data = b"".join(a.wire for a in answers)
        frames = list(split_frames(data[n:n + 7] for n in range(0, len(data), 7)))
        if len(frames) != len(answers):
            raise Unsafe("lost_boundary")
        for wire, answer in zip(frames, answers):
            if wire != answer.wire:
                raise Unsafe("lost_boundary")
            try:
                number, body = unpack(wire)
            except Transient:
                # Never trust the recipient of a damaged outer frame.
                continue
            slot = due.get(number)
            if slot is None or slot.arrival is not None:
                raise Unsafe("foreign_device")
            if any(answer.origin is other.attempt for other in due.values() if other is not slot):
                raise Unsafe("foreign_device")
            slot.arrival = answer, body
        for slot in due.values():
            slot.delivered = True

    def exchange(self, route, request, attempt, fault):
        if not self._guard() or request not in READS or route not in ROUTES:
            raise Unsafe("forbidden")
        reader = self.readers[route]
        stream = self.links[route].exchange
        if (reader.session is None or stream is None or stream.session != reader.session
                or reader.pending is not None or stream.sent or stream.attempt is not attempt
                or reader.expected != (attempt, self.now, *READS[request])
                or stream.block != READS[request] or stream.request != request):
            raise Unsafe("unscheduled_read")
        self.links[route].check(reader.session)
        if fault not in (None, "timeout", "late", "duplicate", "bad_crc", "zero",
                         "outer_crc", "wrong_device", "foreign", "no_origin"):
            raise Unsafe("unknown_injection")
        # A single peer routes by the decoded number, not by which timer fired.
        number, inner = unpack(envelope(self.mapping[route], request))
        recipient = next((r for r, v in REFERENCE.items() if v[0] == number), None)
        if recipient != route or inner != request:
            raise Unsafe("unexpected_destination")
        source = self.links[recipient]
        device = MemoryRTU(source.words())
        stream.sent = True
        device.sendall(inner)
        source.requests += 1
        self.sent[recipient, READS[inner]] += 1
        body = device.pending
        origin = attempt
        if fault == "late":
            origin = object()  # equal bytes, older attempt
        elif fault == "no_origin":
            origin = None
        elif fault == "duplicate":
            body += body
        elif fault == "bad_crc":
            body = body[:-1] + bytes([body[-1] ^ 1])
        elif fault == "zero":
            body = b"\x00"
        elif fault == "wrong_device":
            number = REFERENCE[STAND if route == OSH else OSH][0]
        elif fault == "foreign":
            number = 99
        wire = envelope(number, body)
        if fault == "outer_crc":
            wire = wire[:1] + bytes([wire[1] ^ 1]) + wire[2:]
        return Answer(wire, origin)


def run(cycles=10):
    """Inspect every synthetic cycle, including the counter wrap in a day."""
    if type(cycles) is not int or not 2 <= cycles <= 12000:
        raise ValueError("cycles")
    with TemporaryDirectory() as directory:
        main = MemoryMain(gateway_present=False)
        pair = DirectPair(main, directory, listing(), tagged=True)
        previous = {}
        period = len(PLAN) * 400
        for index in range(cycles):
            pair.advance(period if index else period - 1)
            readings = pair.readings()
            if index == 0:
                if any(readings.values()):
                    raise AssertionError("premature publication")
                continue
            for route, sample in readings.items():
                if sample is None or sample.pressure_cbar != PRESSURE[route]:
                    raise AssertionError("station or sample changed")
                if route in previous and sample.counter_ms - previous[route] != period:
                    raise AssertionError("missing update")
                previous[route] = sample.counter_ms
        if (main.logins != 1 or main.lists != 1
                or pair.sent != {(r, b): cycles for r in ROUTES for b in PLAN}):
            raise AssertionError("unexpected traffic")
        result = dict(simulated=True, logins=main.logins, lists=main.lists,
                      reads=sum(pair.sent.values()), paired_bursts=pair.bursts[2],
                      cycles={r: pair.readers[r].stats["cycles"] for r in ROUTES},
                      published={r: pair.readers[r].stats["published"] for r in ROUTES},
                      counter_wraps={r: pair.readers[r].stats["wraps"] for r in ROUTES})
        pair.stop()
        if main.owner is not None or any(pair.readings().values()):
            raise AssertionError("session still active")
        return result


if __name__ == "__main__":
    print(json.dumps(run()))
