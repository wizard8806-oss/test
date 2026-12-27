"""Two independent viewers and one short-lived, loopback-only test publisher."""
import importlib.util
import json
import shutil
import threading
import time
import unittest
from datetime import datetime, timezone, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from build_oshsky_mobile_demo import ASSETS


def stamp(seconds):
    return datetime.fromtimestamp(seconds, timezone(timedelta(hours=3))).strftime("%Y%m%d%H%M%S")


def sample(start, second):
    run, seq = stamp(start), str(second - start + 1)
    pressure = f"{2.8 + (int(seq) % 10) / 100:.2f}"
    plc = [run, seq, stamp(second), "OK", pressure, "300", "AUTO", "99",
           "Остановлен", "Работа\n35,0 Гц · 19,3 А", "Остановлен", "Остановлен",
           "OK", "END" + run + "/" + seq]
    service = dict(station="kut", source="SERVICE", sampled=second * 1000, published=second * 1000,
                   signal=30, network="4G", mv=11675, state=0)
    return {"plc": plc, "service": service}


class Publisher(BaseHTTPRequestHandler):
    def do_GET(self):
        path = self.path.partition("?")[0]
        second = int(time.time())
        if path == "/NOW.JS":
            data = sample(self.server.start, second)
            body = ("snapshot(" + json.dumps(data) + ");").encode()
        elif path == "/PAST.JS":
            body = f"snapshot({{at:{second * 1000},rows:[],events:[]}});".encode()
        elif path in ("/INDEX.HTM", "/GUARD.JS", "/VIEW.JS"):
            body = (ASSETS / path[1:]).read_bytes()
        else:
            self.send_error(404)
            return
        mime = "text/html" if path.endswith(".HTM") else "application/javascript"
        self.send_response(200)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@unittest.skipUnless(shutil.which("chromium") and importlib.util.find_spec("playwright"),
                     "Chromium and Playwright required")
class HttpTest(unittest.TestCase):
    def test_one_viewer_offline(self):
        from playwright.sync_api import sync_playwright
        server = ThreadingHTTPServer(("127.0.0.1", 0), Publisher)
        self.addCleanup(server.server_close)
        server.start = int(time.time())
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        with sync_playwright() as play:
            browser = play.chromium.launch(executable_path=shutil.which("chromium"))
            a = browser.new_page()
            b = browser.new_page(is_mobile=True, has_touch=True, viewport=dict(width=390, height=844))
            errors = []
            for viewer in (a, b):
                viewer.on("pageerror", lambda err: errors.append(str(err)))
                viewer.goto(f"http://127.0.0.1:{server.server_port}/INDEX.HTM")
            for viewer in (a, b):
                viewer.wait_for_selector("#live", timeout=5000)
            seq = "Number(gate.frame[1])"
            first = b.evaluate(seq)
            self.assertLessEqual(abs(a.evaluate(seq) - first), 1)
            b.context.set_offline(True)
            b.get_by_text("Нет свежих данных ПЛК", exact=True).wait_for(timeout=19000)
            self.assertTrue(b.is_hidden("#live"))
            self.assertFalse(b.text_content("#live"))
            self.assertFalse(b.locator("#sample").inner_text())
            self.assertGreaterEqual(a.evaluate(seq) - first, 14)
            self.assertTrue(a.is_visible("#live"))
            b.context.set_offline(False)
            b.get_by_text("Ждём вторую пробу ПЛК", exact=True).wait_for(timeout=5000)
            self.assertTrue(b.is_hidden("#live"))
            b.wait_for_selector("#live", timeout=5000)
            self.assertGreater(b.evaluate(seq), first)
            self.assertLessEqual(abs(a.evaluate(seq) - b.evaluate(seq)), 1)
            self.assertFalse(errors)
            browser.close()


if __name__ == "__main__":
    unittest.main()
