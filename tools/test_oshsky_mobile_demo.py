"""Exercise the phone demo and the offline reader against archived lab rows. No listening socket, station or VM."""
import csv
import importlib.util
import json
import shutil
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from build_oshsky_mobile_demo import ASSETS, build


class Package(unittest.TestCase):
    def test_standalone(self):
        html = build()
        self.assertIn("default-src 'none'", html)
        self.assertIn("script-src 'sha256-", html)
        self.assertNotIn("<script src=", html)
        self.assertIn("Учебные данные", html)
        self.assertIn('data-demo="true"', html)
        self.assertNotIn('id="probe"', html)


@unittest.skipUnless(shutil.which("chromium") and importlib.util.find_spec("playwright"),
                     "Chromium and Playwright required")
class ViewerTest(unittest.TestCase):
    guided = False

    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        driver = sync_playwright().start()
        cls.addClassCleanup(driver.stop)
        cls.browser = driver.chromium.launch(executable_path=shutil.which("chromium"))
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        page = self.page = self.browser.new_page(viewport={"width": 390, "height": 844},
                                                 is_mobile=True, has_touch=True)
        self.addCleanup(page.close)
        self.errors = []
        page.on("pageerror", lambda err: self.errors.append(str(err)))
        page.on("request", lambda req: self.errors.append(req.resource_type))
        page.route("**/*", lambda route: route.abort())
        # Keep host scheduling out of the one-second publication boundary.
        page.clock.install(time="2026-12-27T08:00:00Z")
        page.clock.pause_at("2026-12-27T08:00:01Z")
        page.set_content(build(check=self.guided))
        page.clock.run_for(2200)
        self.assertTrue(page.locator("#live").is_visible())

    def tearDown(self):
        self.assertEqual(self.errors, [])


class GuidedCheck(ViewerTest):
    guided = True

    def test_guided_offline_check(self):
        p = self.page
        p.tap("#check")
        p.clock.run_for(3200)
        self.assertEqual("2 из 3 · Пробный обрыв", p.inner_text("#result"))
        self.assertEqual("", p.text_content("#live"))
        self.assertIn("4G", p.inner_text("#radio"))
        p.clock.run_for(2000)
        self.assertIn("Первая проба", p.inner_text("#step"))
        self.assertFalse(p.is_visible("#live"))
        p.clock.run_for(1000)
        self.assertEqual("Тест пройден", p.inner_text("#result"))
        self.assertTrue(p.is_visible("#live"))
        p.locator("nav button").nth(3).tap()
        self.assertTrue(p.is_visible("#plot"))
        p.tap("#check")
        p.clock.run_for(6500)
        self.assertEqual("Тест пройден", p.inner_text("#result"))

    def test_guided_check_cannot_pass_when_updates_stop(self):
        p = self.page
        p.tap("#check")
        p.evaluate("document.getElementById('scenario').value='pause'")
        p.clock.run_for(12500)
        self.assertEqual("Тест прерван", p.inner_text("#result"))
        self.assertTrue(p.is_enabled("#check"))


class Phone(ViewerTest):
    def scenario(self, value, ms=1200):
        self.page.select_option("#scenario", value)
        self.page.clock.run_for(ms)

    def paused_frame(self):
        self.page.select_option("#scenario", "pause")
        frame = self.page.evaluate("gate.frame.slice()")
        frame[3] = "GOOD"
        return frame

    def deliver(self, frame, seconds=0):
        if frame is not None:
            frame = frame.copy()
            fmt = "%Y%m%d%H%M%S"
            frame[1] = str(int(frame[1]) + seconds)
            frame[2] = (datetime.strptime(frame[2], fmt) + timedelta(seconds=seconds)).strftime(fmt)
            frame[13] = f"END{frame[0]}/{frame[1]}"
        self.page.evaluate("plc => receiveNow({plc, service:null},gate.epoch)", frame)

    def test_repeated_good_and_republished_pressure(self):
        """Characterize Phone21's shared timestamp, including its limitation."""
        p = self.page
        frame = self.paused_frame()
        pressure = frame[4].replace(".", ",") + " бар"
        last = p.evaluate("date(gate.time).slice(11,19)")
        p.clock.run_for(14999 - p.evaluate("Date.now()-gate.time"))
        self.deliver(frame)
        self.assertIn(pressure, p.inner_text("#live"))
        p.clock.run_for(1)
        self.deliver(frame)
        self.assertEqual("", p.text_content("#live"))
        self.assertIn("Нет свежих данных ПЛК", p.inner_text("#warning"))
        self.assertIn(last, p.inner_text("#warning"))
        # Simulate a publisher copying the same old AI2 into two new frames.
        # Phone21 has no per-channel time to distinguish this from steady pressure.
        p.clock.run_for(1000)
        self.deliver(frame, 16)
        self.assertIn("Ждём вторую пробу ПЛК", p.inner_text("#warning"))
        self.assertEqual("", p.text_content("#live"))
        p.clock.run_for(1000)
        self.deliver(frame, 17)
        self.assertIn(pressure, p.inner_text("#live"))

    def test_observed_pre_disconnect_pair_can_restore_display(self):
        """Counterexample for the existing viewer. Both queued samples predate loss."""
        p = self.page
        frame = self.paused_frame()
        p.clock.run_for(3000 - p.evaluate("Date.now()-gate.time"))
        lost = p.evaluate("Date.now()")
        self.deliver(None)
        self.assertEqual("", p.text_content("#live"))
        p.clock.run_for(300)
        self.deliver(frame, 1)
        self.assertIn("Ждём вторую пробу ПЛК", p.inner_text("#warning"))
        self.assertEqual("", p.text_content("#live"))
        p.clock.run_for(1040)
        self.deliver(frame, 2)
        self.assertEqual(lost - 1000, p.evaluate("gate.time"))
        self.assertIn(frame[4].replace(".", ",") + " бар", p.inner_text("#live"))

    def test_missing_pressure_zero_and_single_drive_loss(self):
        p = self.page
        frame = self.paused_frame()
        frame[4] = "0.00"
        frame[12] = "PRESS"
        p.clock.run_for(1000)
        self.deliver(frame, 1)
        self.assertIn("— бар", p.inner_text("#live"))
        self.assertIn("Давление не подтверждено", p.inner_text("#live"))
        self.assertNotIn("0,00 бар", p.inner_text("#live"))
        frame[12] = "LINK4"
        p.clock.run_for(1000)
        self.deliver(frame, 2)
        self.assertIn("0,00 бар", p.inner_text("#live"))
        self.assertEqual(frame[8:11] + ["Нет данных"], p.locator(".pump .value").all_text_contents())

    def test_channels(self):
        p = self.page
        self.scenario("plc")
        self.assertIn("Нет свежих данных ПЛК", p.inner_text("#warning"))
        self.assertEqual("", p.text_content("#live"))
        self.assertIn("4G", p.inner_text("#radio"))
        self.assertIn("11,675", p.inner_text("#radio"))
        self.assertNotIn("бар", p.inner_text("body"))
        p.evaluate("openPage(2)")
        self.assertIn("Активно", p.locator("#events .card").first.inner_text())
        self.scenario("OK", 2300)
        self.assertTrue(p.locator("#live").is_visible())
        p.evaluate("openPage(2)")
        self.assertIn("Восстановление", p.locator("#events .card").first.inner_text())
        self.scenario("radio")
        self.assertIn("Нет свежей пробы", p.inner_text("#radio"))
        self.assertNotIn("4G", p.text_content("#radio"))
        self.assertIn("бар", p.inner_text("#live"))
        self.assertEqual(4, p.locator(".pump").count())
        for mode, expected in [("PRESS", "— бар"), ("FAULT4", "Код 9"), ("LINK4", "Нет данных")]:
            self.scenario(mode)
            self.assertIn(expected, p.inner_text("#live"))

    def test_bad_quality_and_late_delivery(self):
        p = self.page
        self.scenario("pause", 500)
        p.evaluate("""() => {
          const plc=gate.frame.slice(),previous=gate.epoch;
          plc[3]='BAD';
          receiveNow({plc,service:{station:'kut',source:'SERVICE',state:0,signal:99,
                      network:'4G',mv:11000,sampled:Date.now(),published:Date.now()}},previous);
          receiveNow({plc:gate.frame,service:null},previous);
        }""")
        self.assertEqual("", p.text_content("#live"))
        self.assertNotIn("99", p.inner_text("#radio"))
        self.assertIn("4G", p.inner_text("#radio"))

    def test_pause_resume_and_visibility(self):
        p = self.page
        self.scenario("pause", 16000)
        self.assertFalse(p.locator("#live").is_visible())
        self.assertFalse(p.text_content("#sample"))
        self.assertNotIn("11,675", p.text_content("#radio"))
        self.assertIn("устарел", p.inner_text("#status"))
        self.scenario("OK", 2300)
        self.assertTrue(p.locator("#live").is_visible())
        p.evaluate("() => {window.onpagehide();window.onpageshow()}")
        self.assertFalse(p.locator("#live").is_visible())
        self.assertNotIn("4G", p.inner_text("#radio"))
        p.clock.run_for(2300)
        self.assertTrue(p.locator("#live").is_visible())

    def test_cursor_and_filter(self):
        p = self.page
        p.locator(".pump").nth(1).click()
        self.assertEqual(1, p.locator("#events .card").count())
        p.locator("#events .card").click()
        self.assertIn("ПЧ2", p.inner_text("#episode"))
        self.assertIn("— Гц", p.inner_text("#values"))
        p.click("#prev")
        self.assertNotIn("— Гц", p.inner_text("#values"))
        p.click("#atEvent")
        self.assertIn("— Гц", p.inner_text("#values"))
        p.click("#backEvents")
        p.locator("#events button").first.click()
        self.assertEqual(3, p.locator("#events .card").count())
        p.locator("#events .card").nth(1).click()
        self.assertIn("Нет замера", p.inner_text("#values"))
        self.assertIn("Неполная минута", p.inner_text("#minute"))

    def test_graph_without_events_and_pinned_time(self):
        p = self.page
        p.evaluate("feed=[]")
        p.locator("nav button").nth(3).tap()
        self.assertTrue(p.locator("#eventActions").is_hidden())
        self.assertTrue(p.locator("#point").is_enabled())
        self.assertEqual(1, p.evaluate("$('drive').selectedIndex"))
        self.assertEqual(3, p.locator("#legend strong").count())
        self.assertIn("3,0", p.locator("#legend strong").nth(1).inner_text())
        first = p.evaluate("pos")
        p.clock.run_for(6100)
        self.assertGreater(p.evaluate("pos"), first)
        p.locator("#plot").tap(position={"x": 185, "y": 80})
        chosen = p.evaluate("pos")
        self.assertLess(chosen, first)
        self.assertIn("0,0", p.locator("#legend strong").last.inner_text())
        self.assertFalse(p.text_content("#gapNotice"))
        self.assertAlmostEqual(chosen, p.evaluate("center"), delta=2000)
        p.clock.run_for(6200)
        self.assertEqual(p.evaluate("pos"), chosen)
        p.select_option("#drive", index=0)
        self.assertEqual(p.evaluate("pos"), chosen)
        self.assertIn("0,0", p.locator("#legend strong").last.inner_text())
        p.click("#recent")
        self.assertEqual(p.evaluate("pos"), p.evaluate("rows.at(-1)[0]"))
        p.evaluate("() => {feed=[]; rows=[]; graph()}")
        self.assertIn("Нет записей", p.inner_text("#episode"))
        self.assertFalse(p.text_content("#legend"))
        self.assertFalse(p.text_content("#values"))

    def test_gaps_are_local_to_each_signal(self):
        p = self.page
        p.locator("nav button").nth(3).tap()
        p.select_option("#period", "1800")
        self.assertEqual(3, p.locator("#gaps option").count())
        p.select_option("#gaps", index=1)
        self.assertIn("Нет проб · 23 с", p.inner_text("#gapNotice"))
        self.assertIn("Нет замера", p.inner_text("#values"))
        self.assertEqual(3, p.inner_text("#legend").count("—"))
        p.select_option("#gaps", index=2)
        self.assertIn("Нет частоты · 9 с", p.inner_text("#gapNotice"))
        self.assertEqual(1, p.inner_text("#legend").count("—"))
        p.select_option("#drive", index=2)
        self.assertIn("0,0", p.locator("#legend strong").last.inner_text())
        self.assertFalse(p.text_content("#gapNotice"))
        self.assertEqual(2, p.locator("#gaps option").count())
        p.select_option("#channel", index=2)
        self.assertEqual(1, p.locator("#legend strong").count())
        p.select_option("#period", "120")
        self.assertTrue(p.locator("#gaps").is_hidden())

    def test_same_second_and_evicted_event(self):
        p = self.page
        p.locator("#live .pump").nth(1).tap()
        p.locator("#events .card").first.tap()
        p.evaluate("""() => {
          const clone=rows.find(r=>r[3]===2&&r[0]===pos).slice();
          clone[2]+=10000;clone[4]=42.7;
          rows.push(clone);graph();
        }""")
        p.select_option("#number", index=1)
        self.assertIn("42,7", p.inner_text("#legend"))
        p.evaluate("rows.pop();graph()")
        self.assertIn("отсутствует", p.inner_text("#info"))
        self.assertEqual(3, p.inner_text("#legend").count("—"))
        p.evaluate("feed=[];graph()")
        self.assertIn("Событие отсутствует", p.inner_text("#episode"))
        self.assertFalse(p.text_content("#values"))
        p.click("#recent")
        self.assertIn("Последняя запись", p.inner_text("#episode"))

    def test_shared_time_and_discontinuities(self):
        p = self.page
        result = p.evaluate("""() => {
          const row=(t,run,id,hz=0)=>[t*1000,run,id,2,hz,0,2.6,3];
          const a=row(1,1,1),b=row(2,1,2),c=row(2,1,3,null);
          return [consecutive(a,b),consecutive(b,c),consecutive(a,row(3,1,2)),
                  consecutive(a,row(2,2,2)),consecutive(a,row(2,1,5)),
                  missingRanges([a,b,c],[4]),missingRanges([a,row(3,2,1)],[4])];
        }""")
        self.assertEqual(result, [True, False, False, False, False, [], []])

    def test_lab_excerpt_with_empty_events(self):
        folder = Path(__file__).resolve().parents[1] / "docs/reports/oshsky-phone-view-21"
        rows = []
        for drive in range(1, 5):
            with (folder / f"drive{drive}.csv").open(encoding="utf-8-sig") as stream:
                for record in csv.DictReader(stream):
                    rows.append([int(record[k]) for k in ("observed_ms", "run_id", "seq", "drive")] +
                                [float(record[k]) if record[k] else None for k in
                                 ("hz", "amps", "pressure_bar", "accepted_bar")])
        # Use the lab's actual script callbacks, including asynchronous loading
        # of a PAST.JS with no events and a silent NOW.JS. Fulfil in memory.
        lab = "https://phone21.invalid/"
        sources = {lab + name: (ASSETS / name).read_text(encoding="utf-8")
                   for name in ("INDEX.HTM", "GUARD.JS", "VIEW.JS")}
        sources[lab + "NOW.JS"] = ""
        sources[lab + "PAST.JS"] = (
            "snapshot({at:1797794712000,events:[],rows:" + json.dumps(rows) + "});")
        seen = set()

        def fixture(route):
            url = route.request.url.partition("?")[0]
            if url not in sources:
                self.errors.append("unexpected request")
                route.abort()
                return
            seen.add(url)
            mime = "text/html" if url.endswith(".HTM") else "application/javascript"
            route.fulfill(body=sources[url], content_type=mime + "; charset=utf-8")

        p = self.browser.new_page(viewport={"width": 360, "height": 640},
                                  is_mobile=True, has_touch=True)
        self.addCleanup(p.close)
        p.on("pageerror", lambda error: self.errors.append(str(error)))
        p.route("**/*", fixture)
        p.goto(lab + "INDEX.HTM")
        p.wait_for_function("rows.length > 0", timeout=4000)
        p.locator("nav button").nth(3).tap()
        self.assertEqual(set(sources), seen)
        self.assertEqual(68, p.evaluate("rows.length"))
        self.assertIn("Нет обновлений", p.inner_text("#recent"))
        self.assertFalse(p.locator("#live").is_visible())
        self.assertTrue(p.locator("#eventActions").is_hidden())

        def at(seq, drive):
            p.select_option("#drive", index=drive-1)
            p.evaluate("id => move(rows.find(r=>r[2]===id)[0])", seq)

        def display():
            return [item.replace(chr(160), " ") for item in
                    p.locator("#legend strong").all_text_contents()]

        at(915, 4)
        self.assertEqual(display(), ["3,8 бар", "4,3 бар", "— Гц"])
        selected = p.evaluate("pos")
        p.select_option("#drive", index=2)
        self.assertEqual(display()[-1], "0,0 Гц")
        self.assertEqual(p.evaluate("pos"), selected)
        at(930, 4)
        self.assertEqual(display()[-1], "0,0 Гц")
        at(932, 4)
        self.assertEqual(display(), ["— бар", "4,3 бар", "35,0 Гц"])
        at(1545, 4)
        p.evaluate("move(pos+7000)")
        self.assertIn("Нет замера", p.inner_text("#values"))
        self.assertEqual(display(), ["— бар", "— бар", "— Гц"])

    def test_phone_sizes(self):
        p = self.page
        for width, height in [(320, 640), (360, 640), (390, 844), (640, 360), (844, 390)]:
            p.set_viewport_size(dict(width=width, height=height))
            for size in (16, 21):
                p.evaluate("n => document.body.style.fontSize=n+'px'", size)
                for tab in range(4):
                    with self.subTest(width=width, size=size, tab=tab):
                        p.evaluate("i=>openPage(i)", tab)
                        self.assertEqual(p.evaluate("document.documentElement.scrollWidth"), width)
                        self.assertFalse(p.evaluate("""() => [...document.querySelectorAll('button,select')]
                         .some(b=>b.offsetWidth && b.offsetHeight<44)"""))


if __name__ == "__main__":
    unittest.main()
