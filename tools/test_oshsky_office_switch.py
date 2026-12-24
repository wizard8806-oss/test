"""Use only synthetic data and a temporary fixture, never a local installation."""
from io import BytesIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import oshsky_office_switch as sw
import package_oshsky_office_switch as package
import prepare_oshsky_office as kit
from test_oshsky_office import archive_variables, fixture, profile


def move(path, staged):
    staged.replace(path)


class OfflineSwitch(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.project = self.root / "Projects" / sw.PROJECT
        self.cfg = self.root / "SERVERCFG"
        self.kit = self.root / "Oshsky-Office-1"
        self.backup = self.root / "Oshsky-Rollback-1"
        for folder in (self.project, self.cfg, self.backup):
            folder.mkdir(parents=True)
        self.mbp = self.cfg / sw.PROFILE
        self.svr = self.project / sw.VARIABLES
        self.chart = self.project / sw.TREND
        self.svr.write_bytes(archive_variables(sw.ROTATION))
        self.chart.write_bytes(fixture())
        self.mbp.write_bytes(profile(rotation=sw.ROTATION))
        for path in (self.mbp, self.chart):
            (self.backup / path.name).write_bytes(path.read_bytes())
        self.source = kit.sha(self.mbp.read_bytes())
        for module in (sw, kit):
            self.enterContext(patch.object(module, "SOURCE", self.source))
        result = kit.build(self.project, self.mbp, self.kit)
        self.enterContext(patch.object(sw, "TREND_SHA", result[sw.TREND]))
        self.before = self.files()

    def files(self):
        return {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}

    def pair(self):
        return sw.locate(self.project, self.cfg, self.root)

    def test_install_and_restore(self):
        pair = self.pair()
        self.assertFalse(pair.state())
        sw.switch(pair, True, lambda: None, move)
        self.assertTrue(self.pair().state())
        changes = {p for p, b in self.files().items() if self.before.get(p) != b}
        self.assertEqual(changes, {self.mbp, self.chart})
        for p in changes:
            self.assertEqual(p.read_bytes(), (self.kit/p.name).read_bytes())
        with self.assertRaises(ValueError):
            sw.switch(pair, True, lambda: None, move)
        sw.switch(self.pair(), False, lambda: None, move)
        self.assertEqual(self.before, self.files())

    def test_verify_never_calls_switch_view_or_processes(self):
        pair = self.pair()
        for name in ("switch", "view", "inactive", "client_ready"):
            self.enterContext(patch.object(sw, name, side_effect=AssertionError(name)))
        with patch.object(sw, "local_pair", return_value=pair), patch.object(sw.sys, "argv", ["office.pyz", "verify"]), \
             patch.object(sw.os, "name", "nt"), patch("builtins.print") as output:
            sw.main()
            output.assert_called_with("На диске исходная пара.")
            self.chart.write_bytes(b"changed")
            with self.assertRaises(SystemExit):
                sw.main()
        self.chart.write_bytes(self.before[self.chart])
        self.assertEqual(self.before, self.files())

    def test_reproducible_package_without_station_files(self):
        files = package.kit()
        self.assertEqual(package.packed(files), package.packed(package.kit()))
        self.assertEqual(set(files), {"Readme-RU.txt", "office.pyz", *package.BUTTONS})
        with ZipFile(BytesIO(files["office.pyz"])) as archive:
            self.assertIsNone(archive.testzip())
            self.assertEqual(set(archive.namelist()), {"__main__.py", *(m+".py" for m in package.MODULES)})
        for name, action in package.BUTTONS.items():
            calls = [s for s in files[name].decode("ascii").splitlines() if "python.exe" in s]
            self.assertEqual(len(calls), 1)
            self.assertTrue(calls[0].endswith(f' -I -S -B -X utf8 "%~dp0office.pyz" {action}'))

    def test_failure_before_or_after_either_replace(self):
        pair = self.pair()
        for fault in pair.targets:
            for after in (False, True):
                def fail(path, staged):
                    if path == fault and staged.read_bytes() == (self.kit/path.name).read_bytes():
                        if after:
                            move(path, staged)
                        raise OSError("simulated failure")
                    move(path, staged)
                with self.assertRaisesRegex(RuntimeError, "Оба прежних"):
                    sw.switch(pair, True, lambda: None, fail)
                self.assertEqual(self.before, self.files())

    def test_changed_inputs(self):
        for path in self.before:
            path.write_bytes(self.before[path]+b"x")
            changed = self.files()
            with self.assertRaises((ValueError, AssertionError)):
                sw.switch(self.pair(), True, lambda: None, move)
            self.assertEqual(self.files(), changed)
            path.write_bytes(self.before[path])

    def test_rotation_uses_distinct_single_words(self):
        for label in sw.ROTATION:
            bad = dict(sw.ROTATION)
            bad[label] += 1
            with self.assertRaisesRegex(ValueError, label):
                sw.check_rotation(profile(rotation=bad), self.svr.read_bytes())
            with self.assertRaisesRegex(ValueError, label):
                sw.check_rotation(self.mbp.read_bytes(), archive_variables(set(sw.ROTATION)-{label}))

    def test_busy_at_check_or_before_first_replace(self):
        pair = self.pair()
        for step in (1, 2, 3):
            calls = 0
            def guard():
                nonlocal calls
                calls += 1
                if calls >= step:
                    raise ValueError("busy")
            with self.assertRaises((ValueError, RuntimeError)):
                sw.switch(pair, True, guard, move)
            self.assertEqual(self.before, self.files())

    def test_foreign_edit_during_switch_not_overwritten(self):
        pair = self.pair()
        def edit(path, staged):
            move(path, staged)
            if path == self.mbp:
                self.chart.write_bytes(b"concurrent change")
        with self.assertRaisesRegex(RuntimeError, "Возврат не подтверждён"):
            sw.switch(pair, True, lambda: None, edit)
        self.assertEqual(self.chart.read_bytes(), b"concurrent change")
        self.assertEqual(self.mbp.read_bytes(), self.before[self.mbp])
        self.assertEqual((self.backup/self.chart.name).read_bytes(), self.before[self.chart])

    @patch("oshsky_office_switch.subprocess.Popen")
    @patch("oshsky_office_switch.client_ready")
    def test_view_one_verified_client(self, ready, start):
        pair = self.pair()
        client = self.root / "Simple-Scada 2" / "Client.exe"
        ready.return_value = client
        with self.assertRaises(ValueError):
            sw.view(pair, lambda _: True)
        ready.assert_not_called()
        sw.switch(pair, True, lambda: None, move)
        sw.view(pair, lambda _: False)
        start.assert_not_called()
        sw.view(pair, lambda _: True)
        start.assert_called_once_with(f'"{client}" --host-localhost:8750 --project-"{sw.PROJECT}"',
                                      executable=str(client), cwd=client.parent)
        self.assertTrue(pair.state())

    @patch("oshsky_office_switch.subprocess.Popen")
    @patch("oshsky_office_switch.client_ready")
    def test_view_rechecks_conditions_after_confirmation(self, ready, start):
        pair = self.pair()
        sw.switch(pair, True, lambda: None, move)
        ready.side_effect = [Path("Client.exe"), ValueError("busy")]
        with self.assertRaisesRegex(ValueError, "busy"):
            sw.view(pair, lambda _: True)
        start.assert_not_called()

    def test_reject_link_and_mixed_pair(self):
        self.chart.write_bytes((self.kit/self.chart.name).read_bytes())
        with self.assertRaises(ValueError):
            self.pair().state()
        self.chart.unlink()
        self.chart.hardlink_to(self.backup/self.chart.name)
        with self.assertRaises(ValueError):
            self.pair().state()


if __name__ == "__main__":
    unittest.main()
