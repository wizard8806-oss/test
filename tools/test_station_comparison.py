"""Exercise the comparison screens and the offline observation plan."""
import copy
import importlib.util
import json
from pathlib import Path
import shutil
import tempfile
import threading
import unittest
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import station_comparison as sc


def write_window(folder, kit, drift=0):
    folder.mkdir(exist_ok=True)
    header = {k: kit[k] for k in ("kit", "modem", "main", "service")}
    header.update(seconds=900, startMsk="2026-12-15T12:00:00.000+03:00")
    (folder / "window.json").write_text(json.dumps(header))
    (folder / "markers.csv").write_text("marker,from_msk,to_msk,interval_ms\n"
        f"PlcAliveCounter,12:00:00.000,12:00:20.00{drift},{20000+drift}\n")
    (folder / "service.csv").write_text("measured_ms,csq\n10,99\n"
                                       f"{16000+drift},0\n")
    (folder / "control.csv").write_text("ms,event\n100,tx\n"
        f"{320+drift},rx\n400,tx\n410,break\n600,rx\n")


class Comparison(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.kits = sc.kits(sc.UI / "kits.json")
        self.paths = [self.tmp / x for x in ("a", "b")]
        for i, path in enumerate(self.paths):
            write_window(path, self.kits[i], i)
        self.request = dict(format=sc.FORMAT, inventory=sc.reference(self.kits),
                            stations=[dict(kit="01", name="Ошский"), dict(kit="02", name="Стенд")])

    def test_duplicate_aliases(self):
        for key in ("kit", "modem", "main", "service", "prefix", "id", "cross"):
            with self.subTest(key=key):
                data = copy.deepcopy(self.kits)
                if key == "cross":
                    data[1]["main"] = data[0]["service"]
                else:
                    data[2][key] = data[0][key]
                path = self.tmp / "bad.json"
                path.write_text(json.dumps(data))
                with self.assertRaises(ValueError):
                    sc.kits(path)

    def test_readonly_plan(self):
        stations = sc.plan(self.request, self.kits)["stations"]
        self.assertEqual(len({s["archiveKey"] for s in stations}), 2)
        self.assertEqual(len({s["radioFile"] for s in stations}), 2)
        self.assertTrue(all(not s["commandEnabled"] and not s["enabled"] for s in stations))
        tags = [b for s in stations for b in s["bindings"]]
        self.assertEqual(len({b["item"].casefold() for b in tags}), 234)
        self.assertEqual({b["access"] for b in tags}, {"ReadOnly"})
        self.assertEqual(sum(b["pdu"] in sc.WRITE_WORDS for b in tags), 10)

    def test_reject_binding_access_and_name_changes(self):
        for change in (dict(kit="01"), dict(kit="00"), dict(commandEnabled=True),
                       dict(prefix="x.y."), dict(name="оШСКИй"), dict(name=""), dict(name="a\nb")):
            draft = copy.deepcopy(self.request)
            draft["stations"][1].update(change)
            with self.assertRaises(ValueError):
                sc.plan(draft, self.kits)
        with self.assertRaises(ValueError):
            sc.plan({**self.request, "inventory": "old"}, self.kits)

    def test_recorded(self):
        data = sc.summarize(sc.HISTORY, "16:24:10.166")
        self.assertEqual((data["plc"]["n"], data["delays"], data["plc"]["maximum"]), (121, 1, 21375))
        self.assertEqual((data["reply"]["n"], data["reply"]["median"]), (2205, 290))
        self.assertEqual(data["wait"]["maximum"], 3026)
        self.assertEqual(data["signal"], [20, 23])

    def test_aligned_and_missing(self):
        result = sc.compare(self.paths, self.kits)
        a, b = [s["data"] for s in result["entries"]]
        self.assertEqual(a["delayed"], [[15000, 20000]])
        self.assertEqual(a["series"]["signal"][:3], [None, 0, None])
        self.assertEqual(b["reply"]["n"], 1)
        self.assertEqual(b["reply"]["maximum"], 221)
        self.assertEqual(b["wait"]["maximum"], 79)

    def test_reject_copied_and_retimed(self):
        a,b = self.paths
        for name in ("control.csv", "service.csv", "markers.csv", "window.json"):
            shutil.copyfile(a / name, b / name)
            with self.assertRaises(ValueError):
                sc.compare(self.paths, self.kits)
            write_window(b, self.kits[1], 1)
        header = b / "window.json"
        header.write_text(header.read_text().replace("12:00:00.", "12:00:01."))
        with self.assertRaises(ValueError):
            sc.compare(self.paths, self.kits)

    def test_same_time_different_precision_and_no_plc(self):
        a, b = self.paths
        path = a / "window.json"
        path.write_text(path.read_text().replace("00.000+03:00", "00+0300"))
        (b / "markers.csv").write_text("marker,from_msk,to_msk,interval_ms\n")
        output = sc.compare(self.paths, self.kits)["entries"]
        self.assertEqual(output[0]["startMsk"], output[1]["startMsk"])
        self.assertIsNone(output[1]["data"]["delays"])
        self.assertIsNone(output[1]["data"]["plc"])
        self.assertEqual(output[1]["data"]["series"]["plc"], [None] * 60)

    def test_threshold_and_percentile(self):
        a = self.paths[0]
        (a / "markers.csv").write_text("marker,from_msk,to_msk,interval_ms\n"
            "PlcAliveCounter,12:00:00.000,12:00:15.000,15000\n")
        (a / "control.csv").write_text("ms,event\n10,tx\n15,rx\n20,tx\n35,rx\n")
        data = sc.summarize(a, "12:00:00.000")
        self.assertEqual(data["delays"], 1)
        self.assertEqual(data["reply"], dict(n=2, median=10, p95=15, maximum=15))

    @unittest.skipUnless(shutil.which("chromium") and importlib.util.find_spec("playwright"),
                         "Chromium and Playwright required")
    def test_offline_viewer(self):
        from playwright.sync_api import sync_playwright
        public = self.tmp / "viewer"
        public.mkdir()
        (public / "index.html").write_text(sc.build(self.kits), encoding="utf-8")
        server = ThreadingHTTPServer(("127.0.0.1", 0), partial(SimpleHTTPRequestHandler, directory=str(public)))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        url = "http://127.0.0.1:%s/" % server.server_port
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=shutil.which("chromium"), args=["--no-sandbox"])
            page = browser.new_page()
            page.set_default_timeout(3000)
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.route("**/*", lambda r: r.continue_() if r.request.url == url
                       else (errors.append(r.request.url), r.abort()))
            page.goto(url)
            def click(selector):
                page.locator(selector).click()
            def screen():
                return page.inner_text("#screen")
            for w, h in [(390,844), (768,1024), (1920,1080), (1366,768)]:
                page.set_viewport_size(dict(width=w, height=h))
                for tab in ["catalog","pair","history","compare"]:
                    click('[data-view="%s"]' % tab)
                    self.assertLessEqual(page.evaluate('document.documentElement.scrollWidth'), w)
                if w >= 1366:
                    self.assertLessEqual(page.evaluate('document.body.scrollHeight'), h)
            self.assertIn("ПЛК без обновлений",screen())
            self.assertNotIn("3,9 бар", screen())
            click("[data-scenario=radio]")
            self.assertNotIn("12,1 В", screen())
            self.assertIn("3,9 бар", screen())
            for mode in ("normal", "both", "restored"):
                click("[data-scenario=%s]" % mode)
            self.assertIn("Давление устарело", screen())
            self.assertNotIn("3,9 бар", screen())
            for metric in ("signal","reply","wait","plc"):
                click("[data-metric=%s]" % metric)
                page.locator("#chart").press("ArrowRight")
                self.assertIn("Ошский",page.inner_text(".tooltip"))
            click("[data-view=history]")
            self.assertIn("21,375",screen())
            click("#add")
            self.assertEqual(page.locator("option:disabled[value='01']").count(),1)
            page.fill("input[name=name]", "ОшСКИЙ")
            page.select_option("select","03")
            click("button[type=submit]")
            self.assertIn("занято",page.inner_text("#err"))
            page.fill("input[name=name]", "Северная <Тест>")
            click("button[type=submit]")
            click("#back")
            click("button[type=submit]")
            click("#confirm")
            self.assertIn("Ждёт проверки",screen())
            page.reload()
            click("[data-view=catalog]")
            self.assertIn("Северная <Тест>",screen())
            with page.expect_download() as pending:
                click("[data-download]")
            draft = json.loads(pending.value.path().read_text(encoding="utf-8"))
            self.assertEqual(len(sc.plan(draft,self.kits)["stations"]),3)
            click("[data-view=pair]")
            capture = sc.compare(self.paths, self.kits)
            def upload(data):
                with page.expect_file_chooser() as fc:
                    click("[data-import]")
                fc.value.set_files(dict(name="pair.json",mimeType="application/json",
                                        buffer=json.dumps(data).encode()))
            upload(capture)
            page.wait_for_selector(".graph")
            self.assertIn("одновременно", screen())
            capture["entries"][1]["kit"]="01"
            upload(capture)
            page.wait_for_selector("#notice.error")
            self.assertIn("самим собой",page.inner_text("#notice"))
            self.assertEqual(page.locator(".graph").count(),0)
            click("[data-view=catalog]")
            click('[data-card="2"]')
            click("#remove")
            click("#yes")
            self.assertNotIn("Северная",screen())
            browser.close()
            self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
