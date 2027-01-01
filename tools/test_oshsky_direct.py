"""Closed simulated group, independent FC03 checks and no network."""
import os
import socket
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

from check_oshsky_pressure_pair import frame
from oshsky_direct_lab import (DirectPair, MemoryMain, OSH, STAND, ROUTES, PLAN,
                               Answer, envelope, listing, split_frames, unpack, Unsafe, Transient)


class DirectTests(unittest.TestCase):
    def setUp(self):
        guard = patch.object(socket, "socket", side_effect=AssertionError("network"))
        guard.start()
        self.addCleanup(guard.stop)
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name

    def pair(self, payload=None, *, tagged=True, busy=False):
        main = MemoryMain(gateway_present=busy)
        p = DirectPair(main, self.folder, listing() if payload is None else payload, tagged=tagged)
        self.addCleanup(p.stop)
        return p

    def test_one_group_two_readers_and_two_unused_entries(self):
        for extra in (True, False):
            root = ET.fromstring(listing(with_spares=extra))
            root[:] = list(reversed(root))
            p = self.pair(ET.tostring(root))
            p.advance(14309)
            self.assertEqual(p.readings(), dict.fromkeys(ROUTES))
            p.advance(1)
            self.assertEqual([p.readings()[r].pressure_cbar for r in ROUTES], [272, 104])
            p.advance(71999 - p.now)
            self.assertEqual((p.group.logins, p.group.lists), (1, 1))
            self.assertEqual(p.bursts, {2: 180})
            self.assertEqual(p.sent, {(r, block): 10 for block in PLAN for r in ROUTES})
            for reader in p.readers.values():
                self.assertEqual((reader.stats["cycles"], reader.stats["published"]), (10, 9))
            p.stop()
            self.assertIsNone(p.group.owner)

    def test_no_second_owner_or_unproven_origin(self):
        for busy in (True, None):
            with self.assertRaises(RuntimeError):
                self.pair(busy=busy)
        p = self.pair(tagged=False)
        p.advance(60000)
        self.assertTrue(p.reason)
        self.assertFalse(p.sent)

    def test_ambiguous_or_unconfirmed_tables(self):
        for field, value in (("imei", "2" * 15), ("externalPort", "102"),
                             ("type", None), ("type", "LAB-OTHER"), ("enabled", "false"),
                             ("id", "99"), ("id", "12")):
            root = ET.fromstring(listing())
            item = root[0].find(field)
            if value is None:
                root[0].remove(item)
            else:
                item.text = value
            with self.subTest(field=field, value=value):
                p = self.pair(ET.tostring(root))
                p.advance(20000)
                self.assertEqual(p.reason, "unconfirmed_list")
                self.assertFalse(p.sent)
                self.assertIsNone(p.group.owner)

    def test_disallowed_operations_never_reach_peer(self):
        p = self.pair()
        p.advance(0)
        before = p.sent.copy()
        for function in (3, 4, 5, 6, 15, 16, 23):
            request = frame(bytes([1, function, 255, 254, 0, 1]))
            with self.assertRaises(Unsafe):
                p.exchange(OSH, request, object(), None)
        self.assertEqual(p.sent, before)

    def test_valid_but_unscheduled_request_or_repeat_rejected(self):
        p = self.pair()
        request = frame(bytes([1, 3]) + b"".join(n.to_bytes(2, "big") for n in PLAN[0]))
        with self.assertRaises(Unsafe):
            p.exchange(OSH, request, object(), None)
        self.assertFalse(p.sent)
        p.links[OSH].fault = "timeout"
        p.advance(0)
        stream = p.readers[OSH].pending
        self.assertEqual(request, stream.request)
        for ms in (0, 5000):
            p.advance(ms)
            before = p.sent.copy()
            with self.assertRaises(Unsafe):
                p.exchange(OSH, request, stream.attempt, None)
            self.assertEqual(p.sent, before)

    def test_different_speeds_and_unavailable_stand_sensor(self):
        p = self.pair()
        p.links[STAND].latency = 550
        p.links[STAND].overrides.update({2303: 0, 2511: 0})
        p.advance(30000)
        first, second = (p.readings()[r] for r in ROUTES)
        self.assertEqual(first.pressure_cbar, 272)
        self.assertIsNone(second.pressure_cbar)
        self.assertIsNone(second.hz2_tenths)
        self.assertEqual([p.readers[r].stats["cycles"] for r in ROUTES], [4, 3])

    def test_single_fault_other_station_keeps_publishing(self):
        for broken, healthy in ((OSH, STAND), (STAND, OSH)):
            for fault in ("timeout", "bad_crc", "outer_crc", "duplicate", "late", "no_origin", "zero"):
                with self.subTest(broken=broken, fault=fault):
                    p = self.pair()
                    p.advance(14310)
                    before = p.readings()[healthy].counter
                    p.links[broken].fault = fault
                    p.advance(100)
                    p.links[broken].fault = None
                    p.advance(7200)
                    self.assertIsNone(p.readings()[broken])
                    self.assertNotEqual(before, p.readings()[healthy].counter)
                    p.advance(30000)
                    self.assertTrue(all(p.readings().values()))
                    self.assertEqual((p.group.logins, p.group.lists), (1, 1))

    def test_wrong_recipient_or_swapped_pending_responses_halts_both(self):
        for fault in ("wrong_device", "foreign", "swap"):
            p = self.pair()
            p.advance(14310)
            if fault != "swap":
                p.links[STAND].fault = fault
            p.advance(100)
            if fault == "swap":
                a, b = (p.readers[r].pending for r in ROUTES)
                first, payload_a = unpack(a.answer.wire)
                second, payload_b = unpack(b.answer.wire)
                a.answer = Answer(envelope(second, payload_a), a.answer.origin)
                b.answer = Answer(envelope(first, payload_b), b.answer.origin)
            p.advance(10000)
            self.assertEqual(p.reason, "foreign_device")
            self.assertEqual(p.readings(), dict.fromkeys(ROUTES))
            self.assertIsNone(p.group.owner)

    def test_combined_burst_split_at_every_byte_and_across_escapes(self):
        packets = [envelope(12, bytes(range(256))), envelope(11, bytes([171, 205, 239]))]
        data = b"".join(packets)
        for cut in range(len(data) + 1):
            self.assertEqual(list(split_frames([data[:cut], data[cut:]])), packets)
        self.assertEqual(list(split_frames(bytes([b]) for b in data)), packets)
        for bad in (data[:-1], b"junk" + data, data + b"x", bytes([171]) + bytes(512)):
            with self.assertRaises(Unsafe):
                list(split_frames([bad]))

    def test_common_loss_or_changed_list_in_flight(self):
        for change in ("loss", "owner", "list", "archive", "route"):
            p = self.pair()
            p.advance(14401)
            before = p.sent.copy()
            if change == "loss":
                p.group.disconnect()
            elif change == "owner":
                p.group.owner = "other"
            elif change == "list":
                p.client.receive(listing())
            elif change == "archive":
                p.path.write_bytes(b"{}")
            else:
                p.mapping[OSH], p.mapping[STAND] = p.mapping[STAND], p.mapping[OSH]
            p.advance(60000)
            self.assertEqual(p.sent, before)
            self.assertEqual(p.readings(), dict.fromkeys(ROUTES))
            self.assertEqual(p.reason, "main_changed")
            if change == "owner":
                self.assertEqual(p.group.owner, "other")

    def test_same_bytes_cannot_prove_freshness(self):
        fresh, late = self.pair(), self.pair()
        late.links[OSH].fault = "late"
        for p in fresh, late:
            p.advance(0)
        a, b = (p.readers[OSH].pending for p in (fresh, late))
        self.assertEqual(a.answer.wire, b.answer.wire)
        self.assertIs(a.answer.origin, a.attempt)
        self.assertIsNot(b.answer.origin, b.attempt)
        for p in fresh, late:
            p.advance(310)
        self.assertEqual(fresh.readers[OSH].stats["responses"], 1)
        self.assertEqual(late.readers[OSH].reason, "ambiguous")

    @unittest.skipUnless(os.name == "posix", "POSIX reference fixture")
    def test_envelope_matches_independent_fixture(self):
        from validate_radio_service_01 import cloud
        data = bytes(range(256))
        packet = cloud(11, 0, data)
        self.assertEqual(packet, envelope(11, data))
        self.assertEqual(unpack(packet), (11, data))
        with self.assertRaises(Unsafe):
            unpack(cloud(11, 3))
        for bad in (packet[:-1], packet + packet, cloud(11, 0, data, corrupt=True)):
            with self.assertRaises(Transient):
                unpack(bad)


if __name__ == "__main__":
    unittest.main()
