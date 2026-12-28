"""Offline tests only. No USB driver, physical WRX, serial connection or credentials."""
import contextlib
import io
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch
import zipfile

import relay as r
import stand as st
import wrx


def spec():
    return dict(zip="z", prefs="p", instance=r"USB\VID_1234&PID_5678\TEST",
                export_imei="012345678901234", gateway_imei="012345678901234")


def job():
    now = int(time.time())
    return {"id": "stand-0001", "issued": now, "expires": now + st.TTL,
            "checks": {"action": st.WRX}}


class TestGuard(unittest.TestCase):
    def setUp(self):
        self.app = Mock()
        self.app.same_usb.return_value = self.app.empty.return_value = True
        self.expected = spec()["export_imei"]
        self.job = job()
        self.blank = (9, "")
        self.fresh = (9, self.expected)

    def run_app(self, samples):
        self.app.sample.side_effect = samples
        return wrx.bounded(self.app, self.job, self.expected)

    def test_only_empty_then_fresh(self):
        self.assertEqual(self.run_app([None, self.blank, self.fresh]), st.WRX_MATCH)
        self.app.start.assert_called_once()
        self.app.stop.assert_called_once()
        self.app.empty.assert_called_once()

    def test_stale_or_other_field_rejected(self):
        for samples in ([self.fresh], [self.blank, (8, self.expected)]):
            self.assertEqual(self.run_app(samples), wrx.TIMEOUT)
        self.assertEqual(self.run_app([self.blank, (9, self.expected[::-1])]), wrx.MISMATCH)

    def test_usb_change_and_login_stop(self):
        self.assertEqual(self.run_app([PermissionError()]), wrx.LOGIN)
        self.assertEqual(self.run_app([OSError()]), wrx.INTERRUPTED)
        self.app.same_usb.side_effect = [True, True, True, False]
        self.assertEqual(self.run_app([self.blank, self.fresh]), wrx.USB_LOST)
        self.assertEqual(self.app.stop.call_count, 3)

    def test_release_is_required(self):
        self.app.empty.return_value = False
        self.assertEqual(self.run_app([self.blank, self.fresh]), st.WRX_UNCERTAIN)

    def test_no_time_for_full_session(self):
        self.job["expires"] = int(time.time()) + st.WRX_SECONDS
        self.assertEqual(self.run_app([]), st.WRX_STOP)
        self.app.start.assert_not_called()

    def test_native_retries_do_not_extend_window(self):
        elapsed = [0.]
        def poll():
            elapsed[0] += 1.1  # model WRX reopening its own port
            return None
        with patch("time.monotonic", side_effect=lambda: elapsed[0]), patch("time.sleep"):
            self.assertEqual(self.run_app(poll), wrx.TIMEOUT)
        self.app.start.assert_called_once()
        self.assertEqual(self.app.sample.call_count, 28)
        self.app.stop.assert_called_once()

    def test_watchdog_fires_while_sample_is_stuck(self):
        closed = threading.Event()
        self.app.stop.side_effect = closed.set
        def block():
            self.assertTrue(closed.wait(2))
            return self.fresh
        with patch.object(st, "WRX_SECONDS", .08):
            self.assertEqual(self.run_app(block), wrx.TIMEOUT)
        self.assertTrue(closed.is_set())
        self.app.start.assert_called_once()

    def test_missing_or_altered_evidence_cannot_claim_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            dir_ = Path(tmp)
            confirm = lambda: wrx.confirm_result(dir_, self.job, st.WRX_MATCH, None)
            self.assertEqual(confirm(), (None, "report_withheld"))
            wrx.claim(dir_, self.job)
            with self.assertRaises(FileExistsError):
                wrx.claim(dir_, self.job)
            self.assertEqual(confirm(), (st.WRX_UNCERTAIN, "verify_wrx_closed"))
            wrx.save_result(dir_, self.job, wrx.MISMATCH)
            self.assertEqual(confirm(), (st.WRX_UNCERTAIN, "verify_wrx_closed"))
            wrx.save_result(dir_, self.job, st.WRX_MATCH)
            self.assertEqual(confirm(), (st.WRX_MATCH, None))
            self.job["expires"] += 1
            self.assertEqual(confirm(), (st.WRX_UNCERTAIN, "verify_wrx_closed"))
            self.assertNotIn(self.expected, "".join(p.read_text() for p in dir_.iterdir()))

    def test_strict_inputs(self):
        self.assertEqual(wrx.inputs(spec())[0], self.expected)
        for change in (dict(export_imei="0"*15), dict(gateway_imei=self.expected[:-1]),
                       dict(instance=r"USB\VID_067B&PID_2303\ANY"), dict(instance="COM1"),
                       dict(export_imei=10), dict(mode="diagnose"), dict(port="COM1"),
                       dict(export_imei="0"*15, gateway_imei="0"*15)):
            with self.assertRaises(r.Error):
                wrx.inputs(dict(spec(), **change))

    def test_profile_requires_exact_port_and_local_usb_only(self):
        def make(d):
            return "".join(f"{k}={v}\n" for k, v in d.items()).encode()
        base = dict(wrx.BASE, PORT="COM12")
        self.assertEqual(wrx.profile(make(base)), "COM12")
        for change in ({"CONNECTION-TYPE":"TCP"}, {"CONNECTION":"m2m24_client"},
                       {"PORT":"Авто"}, {"PORT":"COM12 COM13"}, {"PORT":"COM0"}, {"PORT":"COM1\nPORT=COM2"},
                       {"BAUDRATE":"9600"}, {"extra":"unverified"}):
            with self.assertRaises(r.Error):
                wrx.profile(make(dict(base, **change)))

    def test_only_pinned_archive_and_no_preexisting_workspace_content(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            archive, prefs = root / "fake.zip", root / "copy" / wrx.PREFS
            prefs.parent.mkdir(parents=True)
            prefs.write_bytes(b"#fake\nPORT=COM5\nCONNECTION=serial_local\nCONNECTION-TYPE=USB\n"
                              b"BAUDRATE=115200\neclipse.preferences.version=1\n")
            old = prefs.read_bytes()
            (prefs.parent/"ignored").write_bytes(b"unrelated")
            with zipfile.ZipFile(archive, "w") as z:
                z.writestr(wrx.PREFS.as_posix(), "empty")
            config = dict(spec(), zip=str(archive), prefs=str(prefs))
            isolated = root / "work"
            with self.assertRaises(r.Error):
                wrx.prepare_copy(config, isolated)
            self.assertFalse(isolated.exists())
            with patch.object(wrx, "VENDOR_SHA", r.digest(archive.read_bytes())):
                self.assertEqual(wrx.prepare_copy(config, isolated), "COM5")
            self.assertEqual(wrx.profile((isolated/wrx.PREFS).read_bytes()), "COM5")
            self.assertFalse((isolated/wrx.PREFS).with_name("ignored").exists())
            self.assertEqual(prefs.read_bytes(), old)

    def test_only_one_launch_after_approval(self):
        app = self.app
        app.sample.side_effect = [self.blank, self.fresh]
        factory = Mock(return_value=contextlib.nullcontext(app))
        with tempfile.TemporaryDirectory() as tmp, patch.object(wrx, "context", return_value=self.job), \
                patch.object(wrx, "prepare_copy", return_value="COM4"):
            client = Mock(home=Path(tmp))
            def attempt():
                return wrx.execute(client, "thread", io.BytesIO(r.raw(spec())), factory)
            self.assertEqual(attempt(), st.WRX_MATCH)
            with self.assertRaises(FileExistsError):
                attempt()
            factory.assert_called_once()
            app.start.assert_called_once()
            self.assertFalse(factory.call_args.args[0].exists())


if __name__ == "__main__":
    unittest.main()
