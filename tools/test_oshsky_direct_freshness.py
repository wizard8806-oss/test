"""Counterexamples for the direct MAIN lab. No equipment, sockets or publication.

Only timestamped client-visible events cross the boundary between the synthetic
producer and observe(). The producer's ground truth is kept for scoring only.
"""
from collections import Counter, defaultdict
from itertools import product
import socket
import unittest
from unittest.mock import patch

from check_oshsky_pressure_pair import MemoryRTU, frame
from oshsky_direct_lab import (OSH, STAND, ROUTES, READS, envelope, listing,
                               routes, split_frames, unpack)
from oshsky_modbus_readonly import ProtocolError, fc03
from oshsky_reserve import DEADLINE_MS, FRESH_MS, PLAN, RETRY_MS, Reserve, Transient
from oshsky_reserve_lab import Lab


PRESSURE = (2300, 9)
CYCLE = len(PLAN) * 400
OFFSET = PLAN.index(PRESSURE) * 400
QUERIES = {block: raw for raw, block in READS.items()}
LEVEL = {OSH: 272, STAND: 104}


def reply(route, number, block, at, pressure):
    source = Lab()
    source.time = at
    words = source.words()
    words[2302] = pressure
    if route == STAND:
        words[2840] = (words[2840] + 3600) % 65536
    words[2508] = words[3648] = words[2840]
    device = MemoryRTU(words)
    device.sendall(QUERIES[block])
    return envelope(number, device.pending)


def world(target, *, delayed, changed, full, wait=RETRY_MS[0]):
    """Delay a response before the common stream. No TCP reordering.

    In the short case no intervening request goes to this device. The full
    case additionally permits a retained reply to be released after others.
    These are possibilities under test, not claims about TELEOFIS queues.
    """
    table = listing()
    mapping = routes(table)
    lost = 2 * CYCLE + OFFSET
    resume = lost + DEADLINE_MS + wait
    final = resume + CYCLE + OFFSET if full else resume
    end = resume + 2 * CYCLE if full else resume + 800
    normal = [(t, PLAN[t // 400 % len(PLAN)]) for t in range(0, end, 400)]
    affected = [(t, block) for t, block in normal if t <= lost]
    if full:
        affected.extend((resume + i * 400, block) for i, block in enumerate(PLAN * 2))
    else:
        affected.extend([(resume, PRESSURE), (resume + 400, (2840, 17))])
    observed = defaultdict(list)
    observed[0, "list"].append(table)
    observed[lost + DEADLINE_MS, "timer"].append(b"")
    for route in ROUTES:
        number = mapping[route]
        for sent, block in (affected if route == target else normal):
            pressure = LEVEL[route]
            if route == target:
                if sent < final and sent != lost and changed:
                    pressure -= 6
                if sent >= final and delayed:
                    pressure += 18
            observed[sent, "tx"].append(envelope(number, QUERIES[block]))
            incoming = reply(route, number, block, sent, pressure)
            if route == target and sent == lost:
                withheld = incoming
                continue
            if route == target and sent == final:
                if delayed:
                    incoming = withheld  # current reply does not arrive in this window
                truth = (pressure, sent + 310 - (lost if delayed else sent))
            observed[sent + 310, "rx"].insert(0, incoming)
    events = tuple((t, kind, b"".join(parts)) for (t, kind), parts in sorted(observed.items()))
    return events, truth


def decode(inner, block):
    """Use the regular FC03 decoder for bytes already received, never send."""
    replay = MemoryRTU({}, late=inner)
    values = fc03(replay, "rtu-over-tcp", 1, *block)
    if replay.pending:
        raise ProtocolError("trailing bytes")
    return tuple(values)


def observe(events):
    """No origin, attempt, expected sample, or comparison to a saved reply."""
    pending, expired, output = {}, set(), defaultdict(list)
    for at, kind, data in events:
        for number, (sent, block) in list(pending.items()):
            if at - sent >= DEADLINE_MS:
                expired.add((number, block[1]))
                del pending[number]
        if kind == "list":
            devices = {number: name for name, number in routes(data).items()}
            continue
        if kind == "timer":
            continue
        for packet in split_frames(data[k:k+7] for k in range(0, len(data), 7)):
            number, raw = unpack(packet)
            route = devices[number]
            if kind == "tx":
                if number in pending:
                    raise ValueError("more than one current request")
                pending[number] = at, READS[raw]
                continue
            if kind != "rx" or number not in pending:
                raise ValueError("unsolicited input")
            sent, block = pending.pop(number)
            values = decode(raw, block)
            if block == PRESSURE and not Reserve._pressure_ok(dict(enumerate(values, 2300))):
                raise ValueError("pressure quality")
            output[route, block].append((sent, at, values, (number, block[1]) in expired))
    if pending:
        raise ValueError("incomplete observation")
    return output


def compatible():
    """Structural matches only, including the visible outer recipient."""
    mapping = routes(listing())
    counts = Counter()
    for source, first, target, second in product(ROUTES, PLAN, ROUTES, PLAN):
        packet = reply(source, mapping[source], first, 0, LEVEL[source])
        number, data = unpack(packet)
        if number != mapping[target]:
            counts["other_route"] += 1
            continue
        try:
            decode(data, second)
        except ProtocolError:
            counts["wrong_length"] += 1
        else:
            counts["same_block" if first == second else "other_block"] += 1
    return counts


@patch.object(socket, "socket", side_effect=AssertionError("no network"))
class UntaggedTests(unittest.TestCase):
    def test_full_observation_and_policy_costs(self, _):
        errors, ages = Counter(), Counter()
        for route, full, changed, pause in product(ROUTES, (True, False), (True, False),
                                                   (0, 500, 1500, 10000, 60000, 300000)):
            with self.subTest(route=route, full=full, changed=changed, wait=pause):
                inputs = dict(target=route, full=full, changed=changed, wait=pause)
                fresh, truth1 = world(delayed=False, **inputs)
                old, truth2 = world(delayed=True, **inputs)
                self.assertEqual(fresh, old)
                self.assertEqual(truth1, (LEVEL[route], 310))
                self.assertEqual(truth2, (LEVEL[route] + 18,
                                           5310 + pause + (CYCLE + OFFSET if full else 0)))
                ages[truth2[1] >= FRESH_MS] += 1
                result = observe(fresh)
                self.assertEqual(result, observe(old))
                previous, latest = result[route, PRESSURE][-2:]
                self.assertEqual(latest[1] - latest[0], 310)
                self.assertEqual(latest[2][2], LEVEL[route])
                self.assertEqual(previous[2] != latest[2], changed)
                self.assertTrue(latest[3])
                peer = STAND if route == OSH else OSH
                self.assertTrue(all(row[2][2] == LEVEL[peer] and not row[3]
                                    for row in result[peer, PRESSURE]))
                counters = result[route, (2840, 17)]
                self.assertGreater(counters[-1][0], latest[1])
                if full:
                    delta = (counters[-1][2][0] - counters[-2][2][0]) % 65536
                    self.assertIn(delta, (7, 8))
                # Each pair gives exactly one false inclusion or one lost fresh
                # answer for any deterministic accept/reject choice.
                for policy, accept in (("structure", True), ("changed", previous[2] != latest[2]),
                                       ("hold", not latest[3])):
                    errors[policy, "old_admitted" if accept else "fresh_held"] += 1
        self.assertEqual(ages, {True: 32, False: 16})
        self.assertEqual(errors, {("structure", "old_admitted"): 48,
                                  ("changed", "old_admitted"): 24,
                                  ("changed", "fresh_held"): 24,
                                  ("hold", "fresh_held"): 48})

    def test_observer_still_rejects_structural_errors(self, _):
        table = listing()
        number = routes(table)[OSH]
        query = envelope(number, QUERIES[PRESSURE])
        events = ((0, "list", table), (0, "tx", query))
        good = reply(OSH, number, PRESSURE, 0, 272)
        _, inner = unpack(good)
        wrong_crc = inner[:-1] + bytes([inner[-1] ^ 1])
        outer_error = good[:1] + bytes([good[1] ^ 1]) + good[2:]
        for bad in (outer_error, envelope(number, wrong_crc), envelope(number, inner + inner),
                    envelope(number, frame(bytes([1, 0x83, 2]))),
                    reply(OSH, number, PLAN[0], 0, 272), envelope(number, b"\0")):
            with self.assertRaises((ProtocolError, Transient)):
                observe(events + ((310, "rx", bad),))
        with self.assertRaises(ValueError):
            observe(events + ((DEADLINE_MS, "rx", good),))

    def test_every_pair_of_direct_plan_queries(self, _):
        self.assertEqual(compatible(), dict(other_route=648, wrong_length=580,
                                            same_block=36, other_block=32))

    def test_ordinary_reader_stays_closed(self, _):
        from tempfile import TemporaryDirectory
        from oshsky_direct_lab import DirectPair, MemoryMain
        with TemporaryDirectory() as folder:
            pair = DirectPair(MemoryMain(gateway_present=False), folder, listing())
            pair.advance(60000)
            self.assertFalse(pair.sent)
            self.assertTrue(pair.reason)
            self.assertEqual(pair.readings(), dict.fromkeys(ROUTES))


if __name__ == "__main__":
    unittest.main()
