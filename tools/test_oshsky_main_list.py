"""Synthetic two-device lists. No credentials, real routes or network."""
import json
import os
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

from oshsky_main_list_lab import ListClient, MemoryMain


def listing(*rows):
    root = ET.Element("deviceList")
    for row in rows:
        device = ET.SubElement(root, "devices")
        for name, value in row.items():
            ET.SubElement(device, name).text = str(value)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


A = dict(id=11, imei="0" * 14 + "1", externalPort=101, enabled="true")
B = dict(id=12, imei="2" * 15, externalPort=102, enabled="true")


class MainListTest(unittest.TestCase):
    def setUp(self):
        blocked = patch.object(socket, "socket", side_effect=AssertionError("network"))
        blocked.start()
        self.addCleanup(blocked.stop)
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.main = MemoryMain(gateway_present=False)
        self.client = ListClient(self.main, self.folder)

    def test_one_login_one_list_repeated_disk_reads(self):
        path = self.client.receive(listing(dict(A, name="omit", extra="omit"), B))
        for _ in range(10):
            self.assertTrue(self.client.matches_last_receipt(path))
            record = json.loads(path.read_bytes())
            self.assertEqual(record["devices"], [
                dict(id=11, imei=A["imei"], port=101, enabled=True, reported_type=None),
                dict(id=12, imei=B["imei"], port=102, enabled=True, reported_type=None)])
            self.assertNotIn("omit", path.read_text())
        self.assertEqual((self.main.logins, self.main.lists), (1, 1))
        self.assertEqual(list(self.folder.iterdir()), [path])

    def test_existing_gateway_no_login_or_file(self):
        busy = MemoryMain(gateway_present=True)
        with self.assertRaises(RuntimeError):
            ListClient(busy, self.folder)
        self.assertEqual((busy.owner, busy.logins, busy.lists), ("gateway", 0, 0))
        self.assertFalse(list(self.folder.iterdir()))

    def test_unknown_occupancy_no_attempt(self):
        for unknown in (None, 0, ""):
            main = MemoryMain(gateway_present=unknown)
            with self.assertRaises(RuntimeError):
                ListClient(main, self.folder)
            self.assertEqual((main.logins, main.lists), (0, 0))

    def test_second_client_leaves_first_receipt_untouched(self):
        first = self.client.receive(listing(A, B))
        with self.assertRaises(RuntimeError):
            ListClient(self.main, self.folder)
        self.assertTrue(self.client.matches_last_receipt(first))
        self.assertEqual((self.main.logins, self.main.lists), (1, 1))

    def test_reconnect_rebind_delayed_old_list_and_copy(self):
        first = self.client.receive(listing(A, B))
        self.main.disconnect()
        self.assertFalse(self.client.matches_last_receipt(first))
        new = ListClient(self.main, self.folder)
        with self.assertRaises(RuntimeError):
            self.client.receive(listing(A, B))
        current = new.receive(listing(dict(A, id=12), dict(B, id=11)))
        self.assertTrue(new.matches_last_receipt(current))
        self.assertFalse(new.matches_last_receipt(first))
        self.assertEqual([json.loads(p.read_bytes())["devices"][0]["id"]
                          for p in (first, current)], [11, 12])
        current.write_bytes(first.read_bytes())
        self.assertFalse(new.matches_last_receipt(current))
        self.assertEqual((self.main.logins, self.main.lists), (2, 2))

    def test_same_session_changed_port_type_then_original_rows(self):
        paths = []
        for row in (A, dict(A, externalPort=103), dict(A, type="LAB-2"), A):
            paths.append(self.client.receive(listing(row, B)))
            self.assertTrue(self.client.matches_last_receipt(paths[-1]))
            for previous in paths[:-1]:
                self.assertFalse(self.client.matches_last_receipt(previous))
        self.assertEqual((self.main.logins, self.main.lists), (1, 4))

    def test_no_implicit_channel_selection_or_enabling(self):
        other = dict(B, imei=A["imei"], enabled="false", type="LAB-2")
        for rows in ((A, other), (other, A)):
            path = self.client.receive(listing(*rows))
            stored = sorted(json.loads(path.read_bytes())["devices"], key=lambda row: row["id"])
            self.assertEqual([r["imei"] for r in stored], [A["imei"]] * 2)
            self.assertEqual([r["reported_type"] for r in stored], [None, "LAB-2"])
            self.assertFalse(stored[1]["enabled"])
        partial = self.client.receive(listing(dict(id=11, imei=A["imei"])))
        row, = json.loads(partial.read_bytes())["devices"]
        self.assertEqual((row["port"], row["reported_type"], row["enabled"]), (None,) * 3)

    def test_rejected_updates_invalidate_without_relogin(self):
        cases = [listing(), listing(A)[:-1], b"<!DOCTYPE a><deviceList/>",
                 b"x" * 131073, listing(A).replace(b"</id>", b"</id><id>22</id>"),
                 listing(A, dict(B, id=A["id"])), listing(A, dict(B, externalPort=101)),
                 listing(dict(A, id=0)), listing(dict(A, imei=A["imei"][1:])),
                 listing(dict(A, externalPort=65536)), listing(dict(A, enabled="maybe"))]
        for index, payload in enumerate(cases):
            with self.subTest(case=index):
                path = self.client.receive(listing(A, B))
                original = path.read_bytes()
                with self.assertRaises((ValueError, ET.ParseError)):
                    self.client.receive(payload)
                self.assertFalse(self.client.matches_last_receipt(path))
                self.assertEqual(original, path.read_bytes())
        self.assertEqual(self.main.logins, 1)
        self.assertEqual(len(list(self.folder.iterdir())), len(cases))

    def test_failed_publication_and_missing_file(self):
        old = self.client.receive(listing(A, B))
        with patch.object(Path, "replace", side_effect=OSError("simulated failure")):
            with self.assertRaises(OSError):
                self.client.receive(listing(B, A))
        self.assertEqual(list(self.folder.iterdir()), [old])
        self.assertFalse(self.client.matches_last_receipt(old))
        current = self.client.receive(listing(B, A))
        current.unlink()
        self.assertFalse(self.client.matches_last_receipt(current))
        self.assertEqual(self.main.logins, 1)


@unittest.skipUnless(os.name == "posix" and __debug__, "POSIX fixture with CRC assertions")
class FrameTest(unittest.TestCase):
    """One simulated list frame per fresh session. No live stream reader."""

    @staticmethod
    def deliver(client, chunks):
        from validate_radio_service_01 import uncloud
        wire = bytearray()
        for chunk in chunks:
            wire.extend(chunk)
            if 205 in wire:  # frame end in the existing escaped test format
                try:
                    key, command, payload = uncloud(bytes(wire))
                except AssertionError as exc:
                    raise ValueError("bad frame") from exc
                if (key, command) != (0, 2):
                    raise ValueError("unexpected response")
                return client.receive(payload)
        raise EOFError

    @patch.object(socket, "socket", side_effect=AssertionError("network"))
    def test_every_split_and_invalid_frames(self, _socket):
        from validate_radio_service_01 import cloud
        xml = listing(dict(A, name="omitted"), B)
        packet = cloud(0, 2, xml)
        cases = [[packet], [packet[i:i + 1] for i in range(len(packet))]]
        cases.extend([packet[:k], packet[k:]] for k in range(1, len(packet)))
        for i, chunks in enumerate(cases):
            with self.subTest(case=i), TemporaryDirectory() as folder:
                main = MemoryMain(gateway_present=False)
                client = ListClient(main, folder)
                path = self.deliver(client, chunks)
                self.assertTrue(client.matches_last_receipt(path))
                self.assertEqual(list(Path(folder).iterdir()), [path])
                self.assertEqual((main.logins, main.lists), (1, 1))
                rows = json.loads(path.read_bytes())["devices"]
                self.assertEqual([(r["id"], r["imei"], r["port"]) for r in rows],
                                 [(r["id"], r["imei"], r["externalPort"]) for r in (A, B)])
        for bad in (packet[:-1], cloud(0, 2, xml, corrupt=True), cloud(0, 3), cloud(1, 2, xml)):
            with TemporaryDirectory() as folder:
                main = MemoryMain(gateway_present=False)
                client = ListClient(main, folder)
                with self.assertRaises((ValueError, EOFError)):
                    self.deliver(client, [bad])
                self.assertEqual((main.logins, main.lists), (1, 0))
                self.assertFalse(list(Path(folder).iterdir()))


if __name__ == "__main__":
    unittest.main()
