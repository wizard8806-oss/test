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
    def parse(self, lines, elapsed=0, *, diagnostic=False):
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / 'Server.log'
            file.write_bytes(lines)
            js = "const s=require('./stand.cjs');console.log(JSON.stringify(s.decode(s.tail(process.argv[1]),+process.argv[2])))"
            if diagnostic:
                js = js.replace("s.decode(", "s.inspect(")
            result = subprocess.check_output(['node', '-e', js, file, str(int((NOW.timestamp()+elapsed)*1000))],
                                              cwd=ROOT, env={**os.environ, "NODE_OPTIONS": ""})
            self.assertEqual(file.read_bytes(), lines)
            return json.loads(result)

    def test_diagnostics_are_local_and_do_not_accept_partial_data(self):
        for lines, reason in (
            (b"", "empty"),
            (sample(2840, [1], branch="codex"), "empty"),
            (sample(2840, [1], -2), "clock"),
            (sample(2840, [1]).splitlines(keepends=True)[0], "pairs"),
            (sample(2554, [32]), "missing"),
            (series(schema=500), "version"),
            (sample(2840, [1], 15), "stale"),
            (series(counts=(1, 2, 2)), "warming"),
            (b"".join(sample(2840, [i], 9-i) for i in range(3)), "map"),
            (series()+b'[27-12-2026 10:18:44.500] ERR : '+ 'Стенд'.encode()+b': timeout\n', "interrupted")
        ):
            with self.subTest(reason=reason):
                result = self.parse(lines, diagnostic=True)
                self.assertEqual(result["issue"], reason)
                self.assertNotIn("frame", result)

    def test_fresh_data_after_log_rotation(self):
        js = """
        const fs=require('node:fs');
        let elapsed=0;
        global.performance={now:()=>elapsed};
        Date.now=()=>Number(process.argv[3]);
        require('node:timers/promises').setTimeout=async ms=>{
          elapsed+=ms;
          if(elapsed===20000)fs.copyFileSync(process.argv[2],process.argv[1]);
        };
        const source=require('./stand.cjs');
        source.ready(process.argv[1],()=>{}).then(frame=>console.log(JSON.stringify([elapsed,frame?.counter])));
        """
        with tempfile.TemporaryDirectory() as folder:
            log = Path(folder) / 'Server.log'
            next_log = Path(folder) / 'rotated.log'
            for later, expected in ((series(), [20000,5]), (b"", [60000,None])):
                log.write_bytes(sample(2840,[10]))
                next_log.write_bytes(later)
                actual = subprocess.check_output(["node", "-e", js, log, next_log, str(int(NOW.timestamp()*1000))],
                                                 cwd=ROOT, env={**os.environ, "NODE_OPTIONS": ""})
                self.assertEqual(json.loads(actual), expected)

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
