"""Run with python3 test_preview.py in an environment with Playwright and Chromium."""

import shutil
import unittest
from pathlib import Path

from playwright.sync_api import sync_playwright

HTML = Path(__file__).with_name("index.html").read_text(encoding="utf-8")
CANVAS = {"width": 1366, "height": 768}


class PairReview(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pw = sync_playwright().start()
        cls.addClassCleanup(pw.stop)
        cls.browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.page = self.browser.new_page(viewport=CANVAS, offline=True, has_touch=True)
        self.addCleanup(self.page.close)
        self.page.set_default_timeout(4000)
        self.errors, self.requests = [], []
        self.page.on("pageerror", lambda exc: self.errors.append(str(exc)))
        self.page.on("request", lambda req: self.requests.append(req.resource_type))
        self.page.set_content(HTML)

    def tearDown(self):
        self.assertEqual(self.errors, [])
        self.assertEqual(self.requests, [])

    def click(self, *actions):
        for action in actions:
            self.page.locator(f'[data-do="{action}"]').first.click()

    def texts(self, selector):
        return self.page.locator(selector).all_text_contents()

    def sources(self):
        return self.page.locator("[data-source]").evaluate_all(
            "els => els.map(e => e.dataset.source)"
        )

    def test_layout_and_disabled_controls(self):
        for mode in ("normal", "manual", "idle", "gap", "partial", "fault"):
            self.click("mode:" + mode)
            for tab in ("all", "kut", "bench", "charts", "alarms", "diag"):
                with self.subTest(mode=mode, tab=tab):
                    self.click("view:" + tab)
                    self.assertEqual(self.page.locator("nav button:disabled").count(), 2)
                    self.assertEqual(self.page.locator("button:enabled:not([data-do])").count(), 0)
                    if tab in ("kut", "bench"):
                        self.assertEqual(self.page.locator(".readout > div").count(), 4)
                    self.assertNotIn("выше нуля", self.page.locator("main").inner_text().lower())
                    self.assertIn("ЭСКИЗ", self.page.locator("footer").inner_text())
                    clipped = self.page.evaluate("""() =>
                      [...document.querySelectorAll('main, nav, .panel, .entry, .chunk, .row, .seg, footer, button')]
                        .filter(e=>e.scrollHeight>e.clientHeight+2 || e.scrollWidth>e.clientWidth+2)
                        .map(e=>[e.tagName, e.className])""")
                    self.assertEqual(clipped, [])
        for w, h in ((1280, 720), (1920, 1080), (1024, 768)):
            self.page.set_viewport_size(dict(width=w, height=h))
            self.page.wait_for_function("""() => {
              const b=document.querySelector('#frame').getBoundingClientRect();
              return b.x>=-.1 && b.y>=-.1 && b.right<=innerWidth+.1 && b.bottom<=innerHeight+.1 &&
                 (Math.abs(b.width-innerWidth)<1 || Math.abs(b.height-innerHeight)<1);
            }""")

    def test_station_scope_graph_lines_and_comparison(self):
        self.click("view:all")
        self.page.locator(".site").nth(1).click()
        self.assertEqual(self.texts("h1"), ["Стенд"])
        self.assertEqual(self.texts(".pump .absent"), ["Нет тега"] * 4)
        self.click("chart:bench")
        self.assertEqual(self.sources(), ["bench", "bench"])
        self.assertEqual(len(self.texts("[data-read]")), 6)
        for h in (6, 24, 48, 1):
            self.click("hours:" + str(h))
            self.assertEqual(self.page.locator(".plot").first.get_attribute("aria-valuemax"), str(3600*h))
        self.click("line:1", "line:0")
        self.assertEqual(self.page.locator(".line-val[aria-pressed=false]").count(), 1)
        self.click("scope:all")
        self.assertEqual(self.sources(), ["kut", "bench"])
        self.assertEqual(len(self.texts("[data-read]")), 4)
        self.click("compare:frequency")
        self.assertEqual(len(self.texts("[data-read]")), 8)
        self.page.locator(".plot").first.press("ArrowLeft")
        self.assertEqual(self.texts(".legend time"), ["14:59:56"] * 2)

    def test_gap_is_local_and_not_a_zero(self):
        self.click("view:all", "mode:gap")
        self.assertEqual(self.texts(".head-pv strong"), ["—", "4,12"])
        self.assertEqual(self.texts(".site.off .mini b"), ["—"] * 4)
        self.click("view:diag")
        self.assertIn("BAD", self.texts(".diagnostics article")[0])
        self.assertIn("GOOD", self.texts(".diagnostics article")[1])
        self.click("chart:all")
        self.assertEqual(self.texts("[data-read]"), ["—", "—", "4,12", "4,30"])
        self.click("view:kut")
        self.assertEqual(self.texts(".readout strong"), ["—"] * 4)
        self.assertEqual(self.texts(".reading strong"), ["—"] * 8)

    def test_unknowns_and_confirmed_zero_are_distinct(self):
        self.click("view:kut", "mode:idle")
        self.assertEqual(self.texts(".readout > div:nth-child(3) strong"), ["1"])
        self.assertEqual(self.texts(".pump:nth-child(2) .reading strong")[0], "0,0")
        self.assertIn("RUN выдан · 0 Гц", self.texts(".state")[1])
        self.click("view:bench", "mode:partial")
        self.assertEqual(self.texts(".readout strong")[:3], ["—", "4,3", "0"])
        self.assertNotIn("Аварий нет", self.page.locator("main").inner_text())
        self.click("view:charts")
        self.assertEqual(self.texts("[data-read]"), ["—", "4,30"] + ["—"] * 4)

    def test_manual_controls_visible_only_in_operator_manual_example(self):
        for site in ("kut", "bench"):
            self.click("view:" + site, "mode:manual")
            self.assertEqual(len(self.texts(".btn-run")), 4)
            self.assertEqual(len(self.texts(".btn-halt")), 4)
            self.assertEqual(self.page.locator(".pump input").count(), 4)
            self.assertEqual(self.page.locator(".readout input").count(), 0)
            self.assertEqual(self.page.locator('[data-do^="hours:"]').count(), 0)
            self.click("role:viewer")
            self.assertEqual(self.page.locator("input,.pump-line").count(), 0)
            self.click("role:operator", "mode:normal")
            self.assertEqual(self.page.locator(".pump-line").count(), 0)
            self.assertEqual(self.page.locator(".readout input").count(), 1)
        self.click("view:kut", "mode:manual", "run:4")
        self.assertIn("Пуск насоса 4", self.page.locator(".ribbon").inner_text())
        self.click("mode:gap")
        self.assertEqual(self.page.locator("input,.pump-line,.decision").count(), 0)
        self.click("mode:manual")
        self.assertEqual(self.page.locator(".decision").count(), 0)

    def test_pressure_mouse_and_site_scope(self):
        self.assertEqual(self.texts("h1"), ["Кут «Ошский»"])
        pressure = self.page.locator("#target")
        self.assertEqual(pressure.input_value(), "3,0")
        self.click("pad:open", "digit:3", "digit:,")
        self.assertTrue(self.page.locator(".apply").is_disabled())
        self.assertEqual(self.texts("#sp-status"), ["Сейчас 3,0 бар"])
        self.click("digit:2", "digit:0")
        self.assertEqual(pressure.input_value(), "3,20")
        self.assertEqual(self.texts("#sp-status"), ["Сейчас 3,0 бар"])
        pad = self.page.locator("#digits").bounding_box()
        self.assertLess(pad["y"] + pad["height"], self.page.locator(".pumps").bounding_box()["y"])
        self.click("decide:ok")
        self.assertEqual(pressure.input_value(), "3,2")
        self.assertEqual(self.texts("#sp-status"), ["В макете 3,0 → 3,2 бар"])
        self.assertTrue(self.page.locator("#digits").is_hidden())
        self.click("view:all")
        self.assertEqual(self.texts(".site .chunk b.teal"), ["3,20 бар", "4,30 бар"])
        self.click("view:kut", "chart:kut")
        self.assertEqual(self.texts('[data-read="1"]'), ["3,20"])
        self.assertIn("штатных трендов", self.page.locator("main header").inner_text())
        self.click("view:alarms")
        self.assertIn("штатного журнала", self.page.locator("main header").inner_text())

    def test_pressure_direct_keyboard_cancel_and_draft_reset(self):
        pressure = self.page.locator("#target")
        for typed, expected in (("3.20", "3,2"), ("3,4", "3,4"), ("11,90", "11,9")):
            pressure.click()
            self.page.keyboard.type(typed)
            self.assertEqual(pressure.input_value(), typed)
            self.assertTrue(pressure.evaluate("el => el.scrollWidth <= el.clientWidth+1"))
            self.page.keyboard.press("Enter")
            self.assertEqual(pressure.input_value(), expected)
        self.click("view:bench")
        pressure.fill("4.50")
        pressure.press("Enter")
        self.assertEqual(pressure.input_value(), "4,5")
        pressure.fill("3,25")
        pressure.press("Enter")
        self.assertTrue(self.page.locator(".apply").is_disabled())
        self.assertIn("шаг 0,1", self.page.locator("#sp-status").inner_text())
        pressure.press("Escape")
        self.assertEqual(pressure.input_value(), "4,5")
        for away, back in (("view:kut", "view:bench"), ("mode:manual", "mode:normal"),
                           ("role:viewer", "role:operator")):
            self.click("pad:open", "digit:2", away, back)
            self.assertEqual(pressure.input_value(), "4,5")
            self.assertTrue(self.page.locator("#digits").is_hidden())
        self.click("view:kut")
        self.assertEqual(pressure.input_value(), "11,9")
        self.page.reload()
        self.page.set_content(HTML)
        self.assertEqual(pressure.input_value(), "3,0")

    def test_pressure_keypad_taps_and_backspace(self):
        pressure = self.page.locator("#target")
        for act in ("pad:toggle", "digit:4", "digit:,", "digit:9", "digit:erase", "digit:2"):
            self.page.locator(f'[data-do="{act}"]').tap()
        self.assertEqual(pressure.input_value(), "4,2")
        self.click("pad:toggle")
        self.assertTrue(self.page.locator("#digits").is_hidden())
        self.click("decide:cancel")
        self.assertEqual(pressure.input_value(), "3,0")
        self.assertTrue(self.page.locator(".change").is_visible())
        self.click("pad:open", "digit:4", "digit:,", "digit:1", "pad:toggle")
        self.page.keyboard.press("Enter")
        self.assertEqual(self.texts("#sp-status"), ["В макете 3,0 → 4,1 бар"])

    def test_inline_inputs_and_no_command_side_effect(self):
        self.click("view:kut")
        pressure = self.page.locator('[data-set="0"]')
        ok = self.page.locator('[data-do="decide:ok"]')
        for bad in ("-1", "0", "12", "4,24", "NaN", "2e0"):
            pressure.fill(bad)
            self.assertTrue(ok.is_disabled())
        pressure.fill("3,2")
        pressure.press("Escape")
        self.assertEqual(pressure.input_value(), "3,0")
        pressure.fill("3.2")
        pressure.press("Enter")
        self.assertEqual(pressure.input_value(), "3,2")
        self.click("view:bench")
        self.assertEqual(pressure.input_value(), "4,3")
        self.click("view:kut", "mode:manual")
        before = self.texts(".reading strong")
        hz = self.page.locator('[data-set="4"]')
        hz.fill("51")
        self.assertTrue(ok.is_disabled())
        self.click("run:4")
        self.assertFalse(self.texts(".requested"))
        hz.fill("33,5")
        self.click("decide:ok", "run:4")
        self.assertIn("33,5 Гц", self.page.locator(".ribbon").inner_text())
        self.click("decide:cancel")
        self.assertFalse(self.texts(".requested"))
        self.click("run:4", "decide:ok")
        self.assertIn("ничего не отправлено", self.page.locator(".ribbon").inner_text())
        self.click("halt:2")
        self.assertIn("Остановка насоса 2", self.page.locator(".ribbon").inner_text())
        self.click("decide:ok")
        self.assertEqual(before, self.texts(".reading strong"))
        self.click("view:bench")
        self.assertEqual(hz.input_value(), "35,0")

    def test_alarm_sources_and_event_time(self):
        self.click("view:bench", "view:alarms")
        self.assertEqual(self.texts(".entry b"), ["Стенд"] * 2)
        self.assertNotIn("Авария ПЧ", self.page.locator(".event-table").inner_text())
        self.click("filter:open")
        self.assertEqual(self.texts(".entry b"), [])
        self.click("mode:fault")
        self.assertEqual(self.texts(".entry.active b"), ["Стенд"])
        self.click("event:bench:118")
        self.assertEqual(self.sources(), ["bench", "bench"])
        self.assertEqual(self.texts(".legend time"), ["14:58:02"] * 2)
        self.assertEqual(self.texts('[data-read="2"]'), ["0,0"])
        self.click("view:alarms", "scope:all")
        self.assertEqual(len(self.texts(".entry b")), 7)
        self.click("filter:closed")
        self.assertEqual(len(self.texts(".entry b")), 6)
        self.click("event:kut:345")
        self.assertEqual(self.sources(), ["kut", "kut"])
        self.assertEqual(self.texts(".legend time"), ["14:54:15"] * 2)
        self.assertEqual(self.texts("[data-read]"), ["—"] * 6)
        self.click("scope:all")
        self.assertEqual(self.texts(".legend time"), ["14:54:15"] * 2)
        self.assertNotEqual(self.texts("[data-read]")[2], "—")


if __name__ == "__main__":
    unittest.main()
