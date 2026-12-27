"""Cross-check the standalone Node reader against synthetic MasterOPC journal lines."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_oshsky_night_log import frames

ROOT = Path(__file__).resolve().parent
NOW = datetime(2026, 12, 27, 10, 18, 45)


def sample(r, words, age=1, branch="Стенд"):
    return frames(r, words, NOW - timedelta(seconds=age)).replace(b'codex', branch.encode())


def series(counts=(65525, 65534, 5), schema=27110, good=1):
    return b''.join([sample(2840, [counts[0]], 19), sample(2840, [counts[1]], 10),
                     sample(2554, [32], 9), sample(2329, [schema], 8),
                     sample(2300, [12, 0, 280, good, 2, 0, 2, 0, 1], 6),
                     sample(2360, [430], 4),
                     sample(2500, [0, 320, 0, 0, 0, 0, 0, 0, 556, 27401, 1, 2, 0, 2], 3),
                     sample(2840, [counts[2]], 1)])


@unittest.skipUnless(shutil.which("node"), "Node required")
class Reader(unittest.TestCase):
    def parse(self, lines, elapsed=0):
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / 'Server.log'
            file.write_bytes(lines)
            js = "const s=require('./stand.cjs');console.log(JSON.stringify(s.decode(s.tail(process.argv[1]),+process.argv[2])))"
            result = subprocess.check_output(['node', '-e', js, file, str(int((NOW.timestamp()+elapsed)*1000))],
                                              cwd=ROOT, env={**os.environ, "NODE_OPTIONS": ""})
            self.assertEqual(file.read_bytes(), lines)
            return json.loads(result)

    def test_realistic_encodings(self):
        for code, sep in (('cp1251', '::'), ('utf-8', '.'), ('utf-16le', ':')):
            with self.subTest(code):
                f = self.parse(series().decode().replace('::', sep).encode(code))
                self.assertEqual(f['counter'], 5)
                self.assertEqual(f['pressure'], [280, 6000])
                self.assertEqual(f['target'], [430, 4000])
                self.assertEqual(f['hz'], [[0, 3000], [320, 3000], None, None])
                self.assertEqual(f['age'], 9000)

    def test_reject_ambiguous_and_expired(self):
        self.assertIsNone(self.parse(series().replace('Стенд'.encode(), b'codex')))
        self.assertIsNone(self.parse(series().replace('Стенд'.encode(), 'Стенд2'.encode())))
        self.assertIsNone(self.parse(series()[:-3]))
        self.assertIsNone(self.parse(series()[:-6] + b'ff ff\r\n'))
        self.assertIsNone(self.parse(series(counts=(1, 2, 2))))
        self.assertIsNone(self.parse(series(counts=(1, 2, 80))))
        self.assertIsNone(self.parse(series(schema=27111)))
        self.assertIsNone(self.parse(series(), 6))
        self.assertIsNone(self.parse(series()+b'[27-12-2026 10:18:44.500] ERR : '+ 'Стенд'.encode()+b': timeout\n'))

    def test_branches_never_share_a_reply(self):
        req, ans = sample(2840, [6], .5).splitlines(keepends=True)
        self.assertEqual(self.parse(series()+req+ans.replace('Стенд'.encode(), b'codex'))['counter'], 5)
        self.assertEqual(self.parse(series()+req.replace('Стенд'.encode(), b'codex')+ans)['counter'], 5)
        self.assertIsNone(self.parse(series(good=0)+sample(2302, [301, 1], .5, 'codex'))['pressure'])


if __name__ == '__main__':
    unittest.main()
