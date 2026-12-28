"""Optional native smoke tests. Only a local Python sleeper and in-process dummy controls.

No receiver, network, vendor installation, real USB metadata or external UI.
"""
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch


@unittest.skipUnless(sys.platform == "win32", "Windows API")
class Native(unittest.TestCase):
    def test_native_job_stops_only_test_child(self):
        import wrx_windows as win
        import ctypes as c
        import subprocess

        original = win.create_process
        child = []

        def only_sleeper(path, args, *rest):
            self.assertFalse(Path(path).exists())
            # Replace the application entirely in this test. No other executable is present.
            sleep = [sys.executable, "-I", "-B", "-S", "-c", "import time; time.sleep(5)"]
            ok = original(sys.executable, c.create_unicode_buffer(subprocess.list2cmdline(sleep)), *rest)
            if ok:
                child.append(c.cast(rest[-1], c.POINTER(win.Process)).contents.pid)
            return ok

        with tempfile.TemporaryDirectory() as tmp, patch.object(win, "usb_arrival", return_value=1), \
                patch.object(win, "create_process", side_effect=only_sleeper):
            with win.Session(Path(tmp), None, None) as app:
                app.start()
                time.sleep(.15)
                self.assertEqual(len(child), 1)
                self.assertEqual(app.members(), set(child))
                self.assertNotIn(os.getpid(), app.members())
                app.stop()
                self.assertTrue(app.empty())

    def test_read_one_label_on_private_dummy_window(self):
        import wrx_windows as win
        import ctypes as c
        from ctypes import wintypes as w

        create = win.api(win.user, "CreateWindowExW", w.HWND, win.D, win.W, win.W, win.D,
                         c.c_int, c.c_int, c.c_int, c.c_int, w.HWND, win.H, win.H, win.P)
        destroy = win.api(win.user, "DestroyWindow", win.B, w.HWND)
        set_text = win.api(win.user, "SetWindowTextW", win.B, w.HWND, win.W)
        hwnd = create(0, "STATIC", "", 0x80000000, 0, 0, 400, 50, None, None, None, None)
        self.assertTrue(hwnd)
        self.addCleanup(destroy, hwnd)
        lab = create(0, "STATIC", "IMEI:", 0x40000000, 5, 4, 68, 24, hwnd, None, None, None)
        edit = create(0, "EDIT", "", 0x40000800, 80, 4, 220, 24, hwnd, None, None, None)
        self.assertTrue(lab and edit)
        pids = {os.getpid()}
        # Keep all test windows hidden. Use only our own three handles, no enumeration.
        def own(_pids, top=None):
            return [hwnd] if top is None else [lab, edit]
        with patch.object(win, "windows", side_effect=own):
            self.assertEqual(win.imei_field(pids), (edit, ""))
            self.assertTrue(set_text(edit, "012345678901234"))
            self.assertEqual(win.imei_field(pids), (edit, "012345678901234"))
            self.assertTrue(set_text(lab, "other"))
            self.assertIsNone(win.imei_field(pids))


if __name__ == "__main__":
    unittest.main()
