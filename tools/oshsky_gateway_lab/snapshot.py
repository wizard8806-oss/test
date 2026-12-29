"""In-memory scan and publication model. No PLC addresses, driver or I/O."""
from collections import Counter
from dataclasses import dataclass, replace
from functools import lru_cache
from itertools import combinations, combinations_with_replacement
from struct import Struct

from .drain_trials import framed, request
from .zero_stream import ReadStream, Rejected


WORDS = Struct(">11H")
SIZE = WORDS.size + 5
LAYOUT = 0x534E  # synthetic layout discriminator, not a transaction number
MAX_AGE = 2      # arbitrary simulation ticks, not a field timeout


@dataclass(frozen=True)
class Image:
    version: int
    session: int
    channel: int
    pressure: int
    pressure_quality: int
    pressure_age: int
    hz: int
    hz_quality: int
    hz_age: int

    def words(self):
        return (self.version, LAYOUT, self.session, self.channel, self.pressure,
                self.pressure_quality, self.pressure_age, self.hz, self.hz_quality,
                self.hz_age, self.version)

    def publish(self, *, pressure=None, drive=None):
        """Advance one virtual tick. Inputs are new observations even if unchanged.

        None means no acquisition. Ages saturate rather than rolling back to zero.
        The immutable result is pinned throughout assembly of one response.
        """
        change = dict(version=(self.version + 2) & 0xffff,
                      pressure_age=min(65535, self.pressure_age + 1),
                      hz_age=min(65535, self.hz_age + 1))
        if pressure is not None:
            channel, value, quality = pressure
            change.update(channel=channel, pressure=value, pressure_quality=quality, pressure_age=0)
        if drive is not None:
            value, quality = drive
            change.update(hz=value, hz_quality=quality, hz_age=0)
        return replace(self, **change)


def encode(words):
    return framed(bytes((1, 3, WORDS.size)) + WORDS.pack(*words))


def decode(wire):
    """One delimited reply. No attempt to repair or join ambiguous frames."""
    parser = ReadStream()
    parser.request(request(SIZE), 0)
    frame = parser.reply(wire, 1)
    if frame is None or frame[1] != 3:
        raise Rejected("incomplete or exception")
    head, layout, *body, tail = WORDS.unpack(frame[3:-2])
    if layout != LAYOUT:
        raise Rejected("layout")
    if head != tail or head & 1:
        raise Rejected("inconsistent")
    return Image(head, *body)


def assess(wire, reference):
    """Compare publications only. Never assert that a reply belongs to a request.

    An independently established session and recent reference are required.
    Even a forward delta is ambiguous after prolonged loss or counter reuse.
    """
    try:
        image = decode(wire)
    except Rejected as error:
        return str(error)
    if reference is None:
        return "unknown"
    if image.session != reference.session:
        return "session changed"
    delta = (image.version - reference.version) & 0xffff
    if not delta:
        return "repeat" if image == reference else "version conflict"
    if delta >= 0x8000:
        return "old or uncertain"
    if image.channel not in (1, 2, 3, 4) or image.pressure_quality != 1:
        return "pressure quality"
    if image.hz_quality != (2 if image.hz else 1):
        return "drive quality"
    if image.pressure_age > MAX_AGE or image.hz_age > MAX_AGE:
        return "aged input"
    return "advanced"


def compact_trials():
    """Independent eight-word example. Reader and writer advance in word order.

    Only three values change. The data fields each have a quality and an age.
    A pinned reader holds one immutable bank until it has copied all 8 words.
    """
    old = (5, 100, 232, 1, 0, 287, 2, 0)
    new = (5, 101, 246, 1, 0, 294, 2, 0)

    @lru_cache(None)
    def round_trip(words):
        # CRC is calculated on the captured words, including any mixed data.
        body = Struct(">8H")
        frame = framed(bytes((1, 3, body.size)) + body.pack(*words))
        parser = ReadStream()
        parser.request(request(len(frame)), 0)
        verified = parser.reply(frame, 1)
        return body.unpack(verified[3:-2])

    counts = Counter()
    for reads in combinations(range(16), 8):
        banks = [old, list(old)]
        in_place, current, held = [], [], []
        writes = active = 0
        for i, at in enumerate(reads):
            while writes < at - i:
                banks[1][writes] = new[writes]
                writes += 1
                if writes == len(new):
                    active = 1
            if i == 0:
                pinned_bank = active
            in_place.append(banks[1][i])
            current.append(banks[active][i])
            held.append(banks[pinned_bank][i])
        received, switching, pinned = (round_trip(tuple(row)) for row in (in_place, current, held))
        counts.update(total=1, mixed=int(received not in (old, new)),
                      split=int((received[2], received[5]) not in
                                ((old[2], old[5]), (new[2], new[5]))),
                      switching=int(switching not in (old, new)),
                      pinned=int(pinned not in (old, new)))
    return counts


class Banks:
    """One writer, one reader. Hypothetical capture hooks, not FBs I/O.

    Each step is serialized. A write finishes in a free bank before the index
    changes. No hook may release a bank while the reader can still access it.
    """
    def __init__(self, size, initial):
        if size < 2:
            raise ValueError("need a spare bank")
        self.data = [initial] + [None] * (size - 1)
        self.current = 0
        self.held = None

    def begin(self):
        if self.held is not None:
            raise ValueError("busy")
        self.held = (object(), self.current)
        return self.held

    def finish(self, handle):
        # Also applies to a confirmed abort. A client timeout is insufficient.
        if self.held is not handle or handle is None:
            raise ValueError("stale release")
        self.held = None

    def publish(self, row):
        for offset in range(1, len(self.data)):
            bank = (self.current + offset) % len(self.data)
            if self.held is None or bank != self.held[1]:
                self.data[bank] = row
                self.current = bank
                return True
        return False  # skip this publication, never wait inside a scan


def reuse_trials(rows, size, *, release_after=None):
    """Pin before word one. Interleave whole publications with word reads.

    Early release deliberately models a bug. Even indivisible writes can
    produce a mixed response when the original bank is reused.
    """
    width = len(rows[0])
    counts = Counter()
    for schedule in combinations_with_replacement(range(len(rows)), width):
        banks = Banks(size, rows[0])
        handle = banks.begin()
        observed = []
        done = 0
        for i, count in enumerate(schedule):
            if i == release_after:
                banks.finish(handle)
            while done < count:
                done += 1
                if not banks.publish(rows[done]):
                    counts["skipped"] += 1
            observed.append(banks.data[handle[1]][i])
        if release_after is None:
            banks.finish(handle)
        counts.update(total=1, changed=int(tuple(observed) != rows[0]),
                      mixed=int(tuple(observed) not in rows))
    return counts


def overlaps(policy, *, edges_first=False):
    """Count every interleaving of one word reader and one publishing writer.

    Both snapshots are valid. Counts describe schedules, not probabilities.
    There is one atomic operation per 16-bit word and no reset during assembly.
    """
    old = Image(40, 5, 1, 232, 1, 1, 0, 1, 1).words()
    new = Image(42, 5, 2, 246, 1, 0, 287, 2, 0).words()
    last = len(old) - 1
    middle = tuple(range(1, last))
    reads = (0, last, *middle) if edges_first else tuple(range(len(old)))
    if policy in ("one", "mirror"):
        writes = list(enumerate(new))
    elif policy == "guarded":
        writes = [(0, 41), (last, 41)] + [(i, new[i]) for i in middle]
        writes += [(last, new[last]), (0, new[0])]
    else:
        raise ValueError(policy)
    versions = [old]
    for index, word in writes:
        step = list(versions[-1])
        step[index] = word
        versions.append(tuple(step))

    @lru_cache(None)
    def count(w, r, partial):
        if r == len(reads):
            observed = tuple(partial[reads.index(i)] for i in range(len(old)))
            if policy != "one" and (observed[0] != observed[-1] or observed[0] & 1):
                return Counter(blocked=1)
            # Ignore the second marker when testing the single-counter design.
            if observed[:-1] in (old[:-1], new[:-1]):
                return Counter(consistent=1)
            return Counter(mixed=1)
        read = count(w, r + 1, partial + (versions[w][reads[r]],))
        if w == len(writes):
            return read
        return read + count(w + 1, r, partial)

    return count(0, 0, ())


if __name__ == "__main__":
    print("eight words", dict(compact_trials()))
    print("policy,edges_first,total,consistent,blocked,mixed")
    for mode, edges in (("one", False), ("mirror", False), ("guarded", False), ("guarded", True)):
        counts = overlaps(mode, edges_first=edges)
        print(mode, int(edges), sum(counts.values()), counts["consistent"],
              counts["blocked"], counts["mixed"], sep=",")
