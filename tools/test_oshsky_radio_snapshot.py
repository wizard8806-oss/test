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
    def run_reader(self, folder, output='capture.jsonl', *, details=False):
        self.assertIsNotNone(PWSH_EXE, 'PowerShell is required for the file observer tests')
        folder = Path(folder)
        env = os.environ | {
            'XDG_CACHE_HOME': str(folder/'cache'), 'XDG_CONFIG_HOME': str(folder/'config'),
            'XDG_DATA_HOME': str(folder/'store'),
        }
        return subprocess.run(
            [PWSH_EXE, '-NoLogo', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', str(SCRIPT),
             '-RadioDirectory', str(folder), '-OutputPath', str(folder/output),
             '-ExpectedSuffix', '4321', '-Once', *(['-IncludeLastFailure'] if details else [])],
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
            self.assertNotIn('last_failure', row)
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

    def test_previous_timeout_and_transport_have_independent_timestamps(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.publication(tmp)
            folder = Path(tmp)
            command = folder/'radio-command-last.txt'
            transport = folder/'radio-transport-last.txt'
            command.write_text('UTC=2026-12-15T22:47:42.1440000Z RUN='+'a'*32+
                               ' SEQ=687 CMD=148 STATUS=MODEM_TIMEOUT_CMD148')
            transport.write_text('2026-12-15T22:47:41.0000000Z cmd=148 sent=1 targetSelected=1 '
                                 'frames=0 targetFrames=0 ms=8043')
            original = command.read_bytes(), transport.read_bytes()
            result = self.run_reader(tmp, details=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            row = json.loads((folder/'capture.jsonl').read_text())
            self.assertEqual(row['radio']['state'], 0)
            failure = row['last_failure']
            self.assertEqual(failure['command']['sequence'], 687)
            self.assertEqual(failure['command']['cmd'], 148)
            self.assertEqual(failure['transport']['elapsed_ms'], 8043)
            self.assertNotEqual(failure['command']['utc'], failure['transport']['utc'])
            self.assertNotIn('sequence', failure['transport'])
            self.assertEqual((command.read_bytes(), transport.read_bytes()), original)

    def test_invalid_details_are_not_copied_and_do_not_hide_the_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.publication(tmp)
            folder = Path(tmp)
            (folder/'radio-command-last.txt').write_text(
                'UTC=2026-12-15T22:47:42.1440000Z RUN='+'a'*32+' SEQ=687 CMD=148 STATUS=MODEM_TIMEOUT_CMD131')
            (folder/'radio-transport-last.txt').write_text('unexpected-private-line')
            result = self.run_reader(tmp, details=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            text = (folder/'capture.jsonl').read_text()
            self.assertNotIn('unexpected-private-line', text)
            row = json.loads(text)
            self.assertEqual(row['radio']['sequence'], 21)
            self.assertIsNone(row['last_failure']['command'])
            self.assertIsNone(row['last_failure']['transport'])

    def test_capture_cannot_create_a_collector_detail_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ('radio-command-last.txt', 'radio-transport-last.txt'):
                self.assertNotEqual(self.run_reader(tmp, name).returncode, 0)
                self.assertFalse((Path(tmp)/name).exists())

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
