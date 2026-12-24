"""Offline checks only. No driver, serial connection or hardware required."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import oshsky_bench_fatek48 as f


def packet(data):
    total = 0
    for byte in data:
        total = (total + byte) % 256
    return data + format(total, "02X").encode() + b"\x03"


def response(keys, **changes):
    values = dict(f.MARKERS, R02840=65535, R03651=1802, R02512=1, R04043=22081, R04045=20)
    values.update(changes)
    body = "".join(format(values.get(k, 0), "X" if len(k) == 5 else "04X") for k in keys)
    return packet(b"\x0201480" + body.encode())


def fixture(keys, **changes):
    return SimpleNamespace(
        is_open=True, port="mock", baudrate=9600, bytesize=7, parity="E", stopbits=1,
        xonxoff=False, rtscts=False, dsrdtr=False, timeout=1, write_timeout=1,
        in_waiting=0, out_waiting=0, write=Mock(side_effect=len),
        read=Mock(return_value=response(keys, **changes)))


class Bench48(unittest.TestCase):
    def test_published_frames(self):
        # FATEK FBs User's Manual II, Appendix 1-14. Mixed-width example.
        for data, expected in ((b"\x02014803R00001Y0009DWM0000", b"3F"),
                               (b"\x02014805C341003547BA", b"C5")):
            self.assertEqual(f._lrc(data), expected)

    def test_fixed_packets(self):
        for keys in (f.SETUP, f.SAMPLE, f.PROTECTION):
            self.assertEqual(len(keys), len(set(keys)))
            self.assertLessEqual(len(keys), 64)
            for name in keys:
                self.assertRegex(name, r"^(?:[XM]\d{4}|[RD]\d{5}|WY0000)$")
            port = fixture(keys)
            values = f.read_once(port, "mock", keys)
            port.write.assert_called_once_with(packet(
                b"\x020148" + (f"{len(keys):02X}" + "".join(keys)).encode()))
            port.read.assert_called_once_with(len(response(keys)))
            self.assertEqual(values["R02840"], 65535)
            self.assertEqual(values["R03651"], 0x070A)
            self.assertEqual(tuple(values), keys)
            if keys is f.SAMPLE:
                self.assertEqual([values[k] for k in ("R02502", "R02506", "R02512")], [0, 0, 1])
            elif keys is f.PROTECTION:
                self.assertEqual(len(keys), 60)
                self.assertEqual(len(f.request(keys)), 342)
                self.assertEqual(f.reply_length(keys), 165)
            else:
                self.assertEqual(values["R04043"], 0x5641)

    def test_no_send_on_unknown_profile_wrong_line_or_traffic(self):
        port = fixture(f.SETUP)
        for keys in ((), ("R02840",), f.SETUP + ("Y0001",), list(f.SAMPLE)):
            with self.assertRaises(ValueError):
                f.read_once(port, "mock", keys)
        port.write.assert_not_called()
        for name, value in dict(port="other", is_open=False, baudrate=19200, parity="N",
                                bytesize=8, stopbits=2, timeout=None, write_timeout=0,
                                xonxoff=True, rtscts=True, dsrdtr=True, in_waiting=1,
                                out_waiting=1).items():
            port = fixture(f.SETUP)
            setattr(port, name, value)
            with self.assertRaises((OSError, ValueError)):
                f.read_once(port, "mock", f.SETUP)
            port.write.assert_not_called()

    def test_guards(self):
        for key in (*f.STOP, *f.MARKERS):
            for keys in (f.SETUP, f.SAMPLE, f.PROTECTION):
                port = fixture(keys, **{key: 1})
                with self.assertRaises(ValueError):
                    f.read_once(port, "mock", keys)
                self.assertEqual(port.write.call_count, 1)

    def test_protection_monitor(self):
        for name in f.RUN:
            port = fixture(f.PROTECTION, **{name: 1})
            with self.assertRaisesRegex(ValueError, "RUN"):
                f.read_once(port, "mock", f.PROTECTION)
            self.assertEqual(port.write.call_count, 1)
        for i in range(4):
            expected = {f"X{i+1:04d}": 1, f"M{610+i:04d}": 0, f"M{1559+i:04d}": 1,
                        f"M{408+i:04d}": 0, f"R{2510+i:05d}": 0, f"R{3624+i:05d}": 71,
                        "M0620": 1, "R00130": 2}
            port = fixture(f.PROTECTION, **expected)
            result = f.read_once(port, "mock", f.PROTECTION)
            self.assertEqual({key: result[key] for key in expected}, expected)

    def test_no_retry(self):
        for failure in ("short", "timeout", "extra"):
            port = fixture(f.SETUP)
            if failure == "short":
                port.write = Mock(return_value=1)
            elif failure == "timeout":
                port.read = Mock(return_value=b"")
            else:
                def extra(size):
                    port.in_waiting = 1
                    return response(f.SETUP)
                port.read = extra
            with self.assertRaises((ValueError, OSError)):
                f.read_once(port, "mock", f.SETUP)
            self.assertEqual(port.write.call_count, 1)

    def test_damaged_or_wrong_reply(self):
        for keys in (f.SETUP, f.SAMPLE, f.PROTECTION):
            raw = response(keys)
            for i in range(len(raw)):
                with self.assertRaises(ValueError):
                    f.decode(keys, raw[:i])
                with self.assertRaises(ValueError):
                    f.decode(keys, raw[:i] + bytes([raw[i] ^ 1]) + raw[i+1:])
            for bad in (raw * 2, raw + b"x", packet(b"\x0202480" + raw[6:-3]),
                        packet(b"\x0201460" + raw[6:-3]), packet(b"\x0201481" + raw[6:-3]),
                        packet(raw[:30] + b"2" + raw[31:-3]), packet(raw[:-4] + b"z")):
                with self.assertRaises(ValueError):
                    f.decode(keys, bad)


if __name__ == "__main__":
    unittest.main()
