"""Exercise the passive reader on synthetic publications with real PowerShell."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest

from _runtime import PWSH

SCRIPT = Path(__file__).with_name('Watch-OshskyRadioSnapshot.ps1')
PWSH_EXE = shutil.which(PWSH) or (PWSH if Path(PWSH).is_file() else shutil.which('powershell.exe'))


class RadioSnapshotTests(unittest.TestCase):
    def run_reader(self, folder, output='capture.jsonl'):
        self.assertIsNotNone(PWSH_EXE, 'PowerShell is required for the file observer tests')
        folder = Path(folder)
        env = os.environ | {
            'XDG_CACHE_HOME': str(folder/'cache'), 'XDG_CONFIG_HOME': str(folder/'config'),
            'XDG_DATA_HOME': str(folder/'store'),
        }
        return subprocess.run(
            [PWSH_EXE, '-NoLogo', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', str(SCRIPT),
             '-RadioDirectory', str(folder), '-OutputPath', str(folder/output),
             '-ExpectedSuffix', '4321', '-Once'],
            capture_output=True, text=True, env=env, timeout=20,
        )

    def publication(self, folder, state=0, sample=None):
        now = int(time.time())
        if sample is None:
            sample = now-2
        text = f'ARADIO1\nSERVICE\nsynthetic-run\n21\n{now}\n{sample}\n{state}\n18\n2\n11800\n'
        path = Path(folder)/'radio.txt'
        path.write_text(text)
        return path, text

    def test_current_publication_is_read_without_touching_collector_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, before = self.publication(tmp)
            status = Path(tmp)/'radio-service-status.txt'
            status.write_text('SOURCE=SERVICE\nGROUP=9336\nIMEI=000000000004321\nSTATUS=OK\nPASSWORD=synthetic-secret\n')
            status_before = status.read_bytes()
            result = self.run_reader(tmp)
            self.assertEqual(result.returncode, 0, result.stderr)
            text = (Path(tmp)/'capture.jsonl').read_text()
            row = json.loads(text)
            self.assertEqual(row['radio']['csq_raw'], 18)
            self.assertEqual(row['radio']['millivolts'], 11800)
            self.assertGreaterEqual(row['radio']['sample_age_seconds'], 2)
            self.assertEqual(row['collector_status']['configured_modem_suffix'], '4321')
            self.assertTrue(row['collector_status']['matches_expected_suffix'])
            self.assertNotIn('000000000004321', text)
            self.assertNotIn('synthetic-secret', text)
            self.assertEqual(path.read_text(), before)
            self.assertEqual(status.read_bytes(), status_before)
            self.assertFalse((Path(tmp)/'collector.lock').exists())

    def test_missing_files_are_unknown_observations(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = self.run_reader(tmp)
            self.assertEqual(result.returncode, 0, result.stderr)
            row = json.loads((Path(tmp)/'capture.jsonl').read_text())
            self.assertIsNone(row['radio'])
            self.assertIsNotNone(row['radio_read_error'])

    def test_collector_error_does_not_become_fresh_radio_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.publication(tmp, state=2, sample=0)
            result = self.run_reader(tmp)
            self.assertEqual(result.returncode, 0, result.stderr)
            row = json.loads((Path(tmp)/'capture.jsonl').read_text())
            self.assertEqual(row['radio']['state'], 2)
            self.assertIsNone(row['radio']['sample_age_seconds'])

    def test_source_and_existing_capture_cannot_be_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            path, before = self.publication(tmp)
            self.assertNotEqual(self.run_reader(tmp, 'radio.txt').returncode, 0)
            self.assertEqual(path.read_text(), before)
            capture = Path(tmp)/'capture.jsonl'
            capture.write_text('existing')
            self.assertNotEqual(self.run_reader(tmp).returncode, 0)
            self.assertEqual(capture.read_text(), 'existing')


if __name__ == '__main__':
    unittest.main()
