"""Private pipes only. No service, network, external program or station file."""
from multiprocessing import Pipe
import unittest

from oshsky_gateway_lab.pump2_pipes import Peer, now, read, trial


class PipeTests(unittest.TestCase):
    def test_closed_writer_and_empty_message_are_distinct(self):
        reader, writer = Pipe(duplex=False)
        with reader, writer:
            writer.send_bytes(b"")
            with self.assertRaisesRegex(RuntimeError, "empty message"):
                read(reader)
            writer.close()
            self.assertEqual(Peer(writer, reader).read_until(1, now() + 500), b"")

    def test_closed_before_late_response(self):
        status, _, size, sent = trial(9, 5, 1214, "late", "incomplete")
        self.assertEqual((status, size, sent), ("incomplete", 0, None))

    def test_client_sees_only_a_complete_valid_frame(self):
        for fault, verdict in (("split", "accepted"), ("crc", "CRC"),
                               ("double", "unit"), ("write", "invalid read")):
            with self.subTest(fault=fault):
                _, _, size, sent = trial(17, 10, 30, fault, verdict)
                self.assertEqual(size, 17 if fault == "split" else 0)
                self.assertEqual(sent is not None, fault == "split")
