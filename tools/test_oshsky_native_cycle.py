"""No sockets opened. A scripted client and clock exercise the listener."""
import ctypes
from unittest import TestCase
from unittest.mock import patch

from oshsky_gateway_lab import driver_probe, native_cycle as lab
from oshsky_gateway_lab.drain_trials import framed, response


class Client:
    def __init__(self, blocks):
        self.blocks = iter(blocks)
        self.sent = []
        self.ms = 0

    def settimeout(self, seconds):
        if not 0 < seconds <= 15:
            raise AssertionError("invalid timeout")

    def recv(self, count):
        self.ms += 10
        block = next(self.blocks, b"")
        if len(block) > count:
            raise AssertionError("invalid fixture")
        return block

    def sendall(self, frame):
        self.sent.append(frame)

    def simulate(self, worker, step, mode):
        self.ms += 300
        if mode == "bridge" or (mode == "zero" and step == 14):
            self.ms += 501
        elif step == 4 and mode in ("gap945", "gap1214"):
            self.ms += (1197 if mode == "gap945" else 1219) - 300 + 501
        return response(lab.SIZES[step % 18], 1000 + step)


class NativeCycleTests(TestCase):
    def run_client(self, client, mode="direct", busy=False, reader=None):
        with patch.object(lab, "isolation"), \
                patch.object(lab, "monotonic_ns", lambda: client.ms * 1_000_000), \
                patch.object(lab, "select", side_effect=lambda *_: ([client] if busy and client.ms > 10 else [],)), \
                patch.object(lab, "run_read", reader or client.simulate):
            return lab.session(client, mode)

    def test_boundaries_fragmentation_and_markers(self):
        expected = tuple(driver_probe.query(i) for i in range(18))
        self.assertEqual(lab.QUERIES, expected)
        first_extra = {"zero": 501, "gap945": 1398, "gap1214": 1420}
        for mode in lab.MODES:
            delay = 801 if mode == "bridge" else 300
            # Two fragments per request. Period includes the last inter-request gap.
            frames = expected * 5 + expected[:1]
            client = Client(block for frame in frames for block in (frame[:3], frame[3:]))
            period = 18 * (delay + 20)
            first = period + first_extra.get(mode, 0)
            self.assertEqual(self.run_client(client, mode),
                             [(first, first - 10)] + [(period, period - 10)] * 4)
            self.assertEqual(client.sent, [response(driver_probe.size(i % 18), 1000 + i)
                                           for i in range(91)])

    def test_wrong_order_crc_write_truncation_and_extra_byte(self):
        q = lab.QUERIES[0]
        for bad in (lab.QUERIES[1], q[:-1] + bytes([q[-1] ^ 1]),
                    framed(q[:1] + b"\x06" + q[2:6]), q[:3], q + b"\0"):
            client = Client([bad])
            with self.assertRaises(RuntimeError):
                self.run_client(client)
            self.assertEqual(client.sent, [])

    def test_failure_during_exchange_withholds_output(self):
        for opts in (dict(busy=True), dict(reader=lambda *_: response(13, 999))):
            client = Client(lab.QUERIES)
            with self.assertRaises(RuntimeError):
                self.run_client(client, **opts)
            self.assertEqual(client.sent, [])

    def test_must_receive_the_next_boundary(self):
        client = Client(lab.QUERIES * 5)
        with self.assertRaisesRegex(RuntimeError, "early close"):
            self.run_client(client)
        self.assertEqual(len(client.sent), 90)

    def test_fragment_does_not_restart_request_deadline(self):
        client = Client([lab.QUERIES[0][:1], lab.QUERIES[0][1:]])
        with patch.object(lab, "monotonic_ns", side_effect=(0, 0, 14e9, 14e9, 16e9)):
            with self.assertRaisesRegex(RuntimeError, "timeout"):
                lab.receive(client, 0, 180 * lab.SECOND)

    def test_windows_type_check_does_not_trust_adapter_name(self):
        with patch.object(lab.sys, "platform", "win32"), \
                patch.object(lab.socket, "if_nameindex", return_value=[(1, "lo")]), \
                patch.object(ctypes, "WinDLL", create=True) as load:
            def lookup(index, result):
                ctypes.cast(result, ctypes.POINTER(ctypes.c_uint64))[0] = kind << 48
                return error

            load.return_value.ConvertInterfaceIndexToLuid.side_effect = lookup
            kind, error = 24, 0
            lab.isolation()
            for kind, error in ((6, 0), (24, 1)):
                with self.assertRaisesRegex(RuntimeError, "loopback"):
                    lab.isolation()

    def test_isolation_before_socket_creation(self):
        with patch.object(lab.socket, "socket") as create, patch.object(lab.sys, "platform", "linux"):
            for links in ([], [(1, "net")], [(1, "lo"), (2, "net")]):
                with patch.object(lab.socket, "if_nameindex", return_value=links):
                    with self.assertRaisesRegex(RuntimeError, "loopback"):
                        lab.serve("direct")
            with self.assertRaisesRegex(RuntimeError, "expected"):
                lab.serve("external")
            create.assert_not_called()
