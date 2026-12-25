"""In-memory tests. No GUI, network, serial driver or serial device."""
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import Mock, patch

import oshsky_bench_loss as trial
from test_oshsky_bench_fatek48 import fixture, response
from test_oshsky_drive_sim import request


class Loss(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.clock = 10.
        fake = self.enterContext(patch.object(trial, "time"))
        fake.monotonic.side_effect = lambda: self.clock
        self.driver = Mock(VERSION="3.5")
        wheel = Path(trial.sim.__file__).with_name("pyserial-3.5-py2.py3-none-any.whl")
        self.driver.__file__ = str(wheel / "serial" / "__init__.py")
        self.plc = fixture(trial.plc.SETUP)
        self.plc.port = trial.PROGRAMMER
        self.plc.close = Mock(side_effect=lambda: setattr(self.plc, "is_open", False))
        self.plc.read.side_effect = self.read_plc
        self.usb = Mock(is_open=True, port=trial.ADAPTER, baudrate=9600, bytesize=8,
                        parity="N", stopbits=1, timeout=.030, in_waiting=0,
                        xonxoff=False, rtscts=False, dsrdtr=False)
        self.usb.close.side_effect = lambda: setattr(self.usb, "is_open", False)
        self.driver.Serial.side_effect = [self.plc, self.usb]
        self.fields = {}
        self.enterContext(patch.object(trial, "Event")).return_value = self.event = Mock()
        self.event.is_set.return_value = False
        self.event.wait.side_effect = self.advance

    def advance(self, seconds):
        self.clock += seconds
        return False

    def read_plc(self, size):
        i = self.plc.read.call_count - 1
        profile = trial.plc.SETUP if not i else trial.plc.PROTECTION
        self.plc.write.assert_called_with(trial.plc.request(profile))
        values = dict(trial.SETTINGS, R02840=(65534+i) % 65536, D00300=0xA00+i % 10,
                      D00301=0x0103, R02512=0)
        if i == 3 or (not i and self.fields.keys() & trial.SETTINGS.keys()):
            values.update(self.fields)
        pkt = response(profile, **values)
        self.assertEqual(len(pkt), size)
        self.advance(.55)
        return pkt

    def test_manual_gate(self):
        self.enterContext(patch.object(trial.sys, "platform", "win32"))
        self.enterContext(patch.object(Path, "is_file", return_value=True))
        self.enterContext(patch.object(trial.sim, "serial_module", return_value=self.driver))
        prompt = self.enterContext(patch.object(trial.panel, "_windows_prompt"))
        idle = Mock(side_effect=[False, True, True, False])
        with self.assertRaises(trial.panel.Cancelled):
            trial.show(idle, self.root / "blocked")
        prompt.assert_not_called()
        prompt.side_effect = trial.panel.Cancelled()
        with self.assertRaises(trial.panel.Cancelled):
            trial.show(idle, self.root / "cancel")
        prompt.assert_called_once_with(True)
        prompt.side_effect = lambda protection: trial.panel.monotonic()
        with self.assertRaises(trial.panel.Cancelled):
            trial.show(idle, self.root / "changed")
        self.driver.Serial.assert_not_called()

    def test_bad_preconditions_never_open_responder(self):
        for n, values in enumerate((
            {"R04043": 0}, {"R04045": 200}, {"D04043": 0x5608},
            {"D00301": 0x0106}, {"D00300": 3}, {"R03651": 0x0712},
            {"X0008": 1}, {"WY0000": 1}, {"M0740": 1}, {"M1201": 1},
            {"M0610": 1}, {"R02510": 1}, {"R03624": 1}, {"R02840": 0},
        )):
            with self.subTest(values=values):
                self.fields = values
                self.plc.is_open = True
                self.plc.read.reset_mock()
                self.driver.Serial.reset_mock()
                self.driver.Serial.side_effect = [self.plc]
                folder = self.root / str(n)
                folder.mkdir()
                with self.assertRaises(ValueError):
                    trial._trial(self.driver, folder)
                self.assertEqual(self.driver.Serial.call_count, 1)
                self.assertFalse(self.plc.is_open)
                self.usb.write.assert_not_called()

    def test_sequence_and_close_on_bad_frame(self):
        self.usb.read.side_effect = [b"\x01", request(fn=6)[1:]]
        with patch.object(trial, "Thread") as worker, self.assertRaises(trial.sim.UnexpectedFrame):
            trial._trial(self.driver, self.root)
        self.assertEqual(self.plc.read.call_count, 6)
        self.assertEqual(self.driver.Serial.call_count, 2)
        worker.return_value.join.assert_called_once()
        self.usb.write.assert_not_called()
        self.assertFalse(self.usb.is_open or self.plc.is_open)
        self.assertIn("outside the", (self.root / "events.csv").read_text())

    def test_button_runs_one_session_and_releases_both_handles(self):
        self.enterContext(patch.object(trial.sys, "platform", "win32"))
        self.enterContext(patch.object(Path, "is_file", return_value=True))
        self.enterContext(patch.object(trial.sim, "serial_module", return_value=self.driver))
        self.enterContext(patch.object(trial.panel, "_windows_prompt",
                                      side_effect=lambda _: trial.panel.monotonic()))
        self.enterContext(patch.object(trial, "Thread"))
        checks = []

        def idle():
            self.driver.Serial.assert_not_called()
            checks.append(True)
            return True

        def respond(port, log, seconds, delay, *, frame_timeout_s, loss_trial):
            self.assertEqual((seconds, delay, frame_timeout_s, loss_trial), (150, .1, .03, True))
            self.assertEqual(len(checks), 2)
            self.assertIsInstance(log, trial.panel.PanelLog)
            self.assertEqual(self.plc.read.call_count, 6)
            self.assertTrue(self.plc.is_open and self.usb.is_open)
            self.usb.read.return_value = b"\x01"
            port.read(1)
            self.advance(.1)
            port.write(trial.sim.answer(request()))
            return [1, 0, 0, 0]

        with patch.object(trial.sim, "listen", side_effect=respond) as listen:
            self.assertEqual(trial.show(idle, self.root / "new"), [1, 0, 0, 0])
        listen.assert_called_once()
        self.usb.write.assert_called_once_with(trial.sim.answer(request()))
        self.assertFalse(self.usb.is_open or self.plc.is_open)

    def test_close_failure_still_releases_other_handle(self):
        self.usb.close.side_effect = OSError("close error")
        with patch.object(trial, "Thread"), patch.object(trial.sim, "listen"), \
                self.assertRaisesRegex(OSError, "close error"):
            trial._trial(self.driver, self.root)
        self.plc.close.assert_called_once()
        self.assertFalse(self.plc.is_open)

    def test_zero_activity_and_frozen_programmer_stop(self):
        for values, reason in (({"D00300": 0x0A02}, "poll did not advance"),
                               ({"R02840": 0}, "PLC clock")):
            self.fields = values
            self.plc.read.reset_mock()
            guard = trial._Watch(self.plc, StringIO())
            for _ in range(3):
                guard.sample(before=True)
            with self.assertRaisesRegex(ValueError, reason):
                guard.sample(before=True)

    def test_busy_adapter_closes_programmer(self):
        self.driver.Serial.side_effect = [self.plc, OSError("busy")]
        with patch.object(trial, "Thread") as worker, self.assertRaisesRegex(OSError, "busy"):
            trial._trial(self.driver, self.root)
        self.assertEqual(self.driver.Serial.call_count, 2)
        worker.return_value.join.assert_called_once()
        self.assertFalse(self.plc.is_open)

    def test_stop_during_reply_delay(self):
        guard = trial._Watch(self.plc, StringIO())
        guard.sample(before=True)
        usb = trial._Supervised(self.usb, guard)
        self.usb.read.return_value = b"\x01"
        usb.read(1)
        self.advance(.1)
        self.plc.read.side_effect = OSError("control read failed")
        guard.monitor()
        self.event.set.assert_called_once()
        with self.assertRaisesRegex(OSError, "control read failed"):
            usb.write(b"no")
        self.usb.write.assert_not_called()

    def test_no_writes_if_stale_or_late(self):
        guard = trial._Watch(self.plc, StringIO())
        guard.sample(before=True)
        usb = trial._Supervised(self.usb, guard)
        self.usb.read.return_value = b"\x01"
        usb.read(1)
        self.advance(.131)
        with self.assertRaises(trial.sim.UnexpectedFrame):
            usb.write(b"no")
        self.advance(2.)
        with self.assertRaises(TimeoutError):
            usb.write(b"no")
        self.usb.write.assert_not_called()

    def test_no_overwrite(self):
        (self.root / "events.csv").write_text("old")
        with self.assertRaises(FileExistsError):
            trial._trial(self.driver, self.root)
        self.driver.Serial.assert_not_called()
        self.assertEqual((self.root / "events.csv").read_text(), "old")


if __name__ == "__main__":
    main()
