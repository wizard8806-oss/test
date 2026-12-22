"""Exercise only the isolated listener with synthetic test vectors on loopback."""
import json
import os
from pathlib import Path
import shutil
import socket
import struct
import subprocess
import tempfile
import time
import unittest

SHELL = shutil.which("pwsh") or shutil.which("powershell.exe")
LAB = Path(__file__).resolve().with_name("Watch-OshskyLabRegister.ps1")
READ = bytes.fromhex("DD03007B0001E74F")
REPLY = bytes.fromhex("DD030200006997")
SINGLE = bytes.fromhex("DD06007B109266E2")
MULTI = bytes.fromhex("DD10007B0001021092E8B3")


@unittest.skipUnless(SHELL, "PowerShell required")
class LabListener(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.log = Path(folder.name, 'results.jsonl')

    def start(self, mode='Hold'):
        cmd = [SHELL, '-NoProfile', '-NonInteractive', '-File', str(LAB),
               '-Log', str(self.log), '-Mode', mode, '-Seconds', '3']
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(self.shutdown, self.proc)
        self.assertEqual(json.loads(self.proc.stdout.readline())['event'], 'ready-' + mode)

    @staticmethod
    def shutdown(proc):
        if proc.poll() is None:
            proc.terminate()
        proc.communicate(timeout=6)

    def channel(self):
        self.assertIsNone(self.proc.poll())
        return socket.create_connection(('127.0.0.1', 42337), timeout=1)

    def report(self, *, success=True):
        _, err = self.proc.communicate(timeout=9)
        self.assertEqual(self.proc.returncode == 0, success, err)
        rows = [json.loads(line) for line in self.log.read_text().splitlines()]
        ticks = [row['ms'] for row in rows]
        self.assertEqual(ticks, sorted(ticks))
        self.assertEqual(rows[-1]['event'], 'end' if success else 'incomplete-or-error')
        return rows

    def check_reply(self, channel):
        data = bytearray()
        while len(data) < len(REPLY):
            chunk = channel.recv(len(REPLY) - len(data))
            self.assertTrue(chunk)
            data.extend(chunk)
        self.assertEqual(data, REPLY)

    def test_hold(self):
        self.start()
        with self.channel() as c:
            c.sendall(READ[:2])
            time.sleep(.05)
            c.sendall(READ[2:])
            self.check_reply(c)
            c.sendall(SINGLE + MULTI)
            c.settimeout(.25)
            with self.assertRaises(socket.timeout):
                c.recv(128)
            c.settimeout(1)
            c.sendall(READ)
            self.check_reply(c)
        with self.channel() as c:
            c.sendall(MULTI + READ)
            self.check_reply(c)
        rows = self.report()
        self.assertEqual([r['session'] for r in rows if r['event'] == 'reply'], [1, 1, 2])
        writes = [(r['session'], bytes.fromhex(r['hex'])) for r in rows
                  if r['event'] == 'write-no-reply']
        self.assertEqual(writes, [(1, SINGLE), (1, MULTI), (2, MULTI)])

    def test_drop(self):
        self.start('Drop')
        with self.channel() as c:
            c.sendall(MULTI)
            self.assertEqual(c.recv(128), b'')
        with self.channel() as c:
            c.sendall(READ)
            self.check_reply(c)
        events = [r['event'] for r in self.report()]
        self.assertEqual(events, ['ready-Drop', 'open', 'write-no-reply', 'drop', 'close',
                                  'open', 'read', 'reply', 'close', 'end'])

    def test_reset(self):
        self.start()
        with self.channel() as c:
            c.sendall(SINGLE + READ)
            self.check_reply(c)
            fmt = 'hh' if os.name == 'nt' else 'ii'
            c.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack(fmt, 1, 0))
        with self.channel() as c:
            c.sendall(READ)
            self.check_reply(c)
        self.assertEqual([r['session'] for r in self.report() if r['event'] == 'reply'], [1, 2])

    def test_invalid(self):
        for frame in (READ[:5], SINGLE[:-1]+b'\x00', b'\x01\x03', b'\xdd\x05',
                      bytes.fromhex('DD03007B0002A74E'), bytes.fromhex('DD03007C0001568E'),
                      bytes.fromhex('DD10007B0001031092B973')):
            with self.subTest(frame=frame.hex()):
                self.start()
                with self.channel() as c:
                    c.sendall(frame)
                    c.shutdown(socket.SHUT_WR)
                    self.assertEqual(c.recv(128), b'')
                rows = self.report(success=False)
                self.assertEqual(bytes.fromhex(rows[-1]['hex']), frame)
                self.assertEqual(len(rows), 3)
                self.log.unlink()

    def test_refuse_overwrite(self):
        self.log.write_text('previous')
        cmd = [SHELL, '-NoProfile', '-NonInteractive', '-File', str(LAB),
               '-Log', str(self.log), '-Seconds', '1']
        result = subprocess.run(cmd, timeout=8, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.log.read_text(), 'previous')


if __name__ == '__main__':
    unittest.main()
