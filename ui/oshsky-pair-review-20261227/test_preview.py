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
        for mode in ("normal", "outlier", "manual", "idle", "gap", "recovery", "partial", "fault"):
            self.click("mode:" + mode)
            for tab in ("all", "kut", "bench", "charts", "alarms", "diag"):
                with self.subTest(mode=mode, tab=tab):
                    self.click("view:" + tab)
                    self.assertEqual(self.page.locator("nav button:disabled").count(), 2)
                    self.assertEqual(self.page.locator("button:enabled:not([data-do])").count(), 0)
                    if tab in ("kut", "bench"):
                        self.assertEqual(self.page.locator(".readout > div").count(), 5)
                    self.assertNotIn("выше нуля", self.page.locator("main").inner_text().lower())
                    self.assertIn("ЭСКИЗ", self.page.locator("footer").inner_text())
                    clipped = self.page.evaluate("""() =>
                      [...document.querySelectorAll('main, nav, .panel, .entry, .chunk, .row, .seg, footer, button, .readout > div, .auto-setting, .entry-box')]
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
        self.assertEqual(self.texts(".readout strong"), ["—"] * 5)
        self.assertEqual(self.texts(".reading strong"), ["—"] * 12)

    def test_pressure_belongs_to_each_pump(self):
        sensors = ".pump .reading .pv"
        for site, expected in (("kut", ["2,86", "2,88", "2,84", "2,90"]),
                               ("bench", ["4,12", "4,10", "4,14", "4,08"])):
            self.click("view:" + site)
            for mode in ("normal", "manual"):
                self.click("mode:" + mode)
                self.assertEqual(self.texts(".reading small"), ["Частота, Гц", "Ток, А", "Давление, бар"] * 4)
                self.assertEqual(self.texts(sensors), expected)
        self.click("mode:partial")
        self.assertEqual(self.texts(sensors), ["—"] * 4)
        self.click("view:kut")
        self.assertEqual(self.texts(sensors), ["2,86", "2,88", "2,84", "2,90"])
        self.page.evaluate("""() => {
          const s = station('kut');
          s.sensorBar = [2.86, null, 0, 2.90];
          document.querySelector('.pumps').innerHTML = [1,2,3,4].map(i => pumpPanel(s,i)).join('');
        }""")
        self.assertEqual(self.texts(sensors), ["2,86", "—", "0,00", "2,90"])
        self.assertEqual(self.texts(".readout strong")[0], "2,86")

    def test_header_median_requires_three_readings_and_keeps_pump_order(self):
        for readings, expected in (([10.02, 5.50, 9.96, 10], 10),
                                   ([0.04, 3.22, 0, 0.02], 0.02),
                                   ([2.86, 3.22, None, 2.90], None)):
            with self.subTest(readings=readings):
                result = self.page.evaluate("""sensorBar => {
                  const value = headerPressure({outlier: 2, sensorBar});
                  return [value, sensorBar];
                }""", readings)
                self.assertEqual(result, [expected, readings])

    def test_outlier_median_does_not_switch_the_plc_source(self):
        self.click("view:kut")
        nominal = self.texts(".reading strong")
        self.click("mode:outlier")
        for channel, pressure, peers in ((3, "2,86", "2,86–2,90"), (1, "3,22", "2,84–2,90")):
            with self.subTest(channel=channel):
                expected = nominal.copy()
                expected[channel * 3 - 1] = "3,22"
                self.assertEqual(self.texts(".reading strong"), expected)
                self.assertEqual(self.texts(".reading strong.warm"), ["3,22"])
                self.assertEqual(self.page.locator(".reading .icon").count(), 1)
                self.assertEqual(self.texts(".readout small")[0], "Давление · медиана трёх")
                self.assertEqual(self.texts(".readout strong.pv"), ["2,88"])
                self.assertEqual(self.page.locator(".readout > div:first-child .icon").count(), 0)
                self.assertIn(f"Проверьте датчик № {channel}", self.texts(".ribbon")[0])
                self.assertIn(peers, self.texts(".ribbon")[0])
                self.assertIn("Насос 2", self.texts(".pump.work h2")[0])
                self.click("chart:kut")
                self.assertEqual(self.texts("[data-read]")[0], pressure)
                self.click("view:bench")
                self.assertEqual(self.texts(".reading .pv"), ["4,12", "4,10", "4,14", "4,08"])
                self.click("view:kut", "example:1" if channel == 3 else "example:3")
        self.click("mode:gap")
        self.assertEqual(self.texts(".reading strong"), ["—"] * 12)
        self.click("mode:normal")
        self.assertEqual(self.texts(".reading strong"), nominal)

    def test_two_pairs_keep_all_readings_without_a_consensus(self):
        self.click("view:kut")
        expected = self.texts(".reading strong")
        expected[2::3] = ["2,88", "2,88", "3,22", "3,22"]
        self.click("mode:outlier", "example:split")
        self.assertIn("ПЛК на связи", self.texts("header")[0])
        self.assertEqual(self.texts(".readout small")[0], "Давление · расхождение")
        self.assertEqual(self.texts(".readout strong.warm"), ["—"])
        self.assertEqual(self.texts(".reading strong"), expected)
        self.assertEqual(self.page.locator(".reading .icon, .reading .warm").count(), 0)
        self.assertIn("Датчики расходятся", self.texts(".ribbon")[0])
        self.assertNotIn("Проверьте датчик", self.texts(".ribbon")[0])
        self.click("chart:kut")
        self.assertEqual(self.texts("[data-read]")[0], "2,88")
        self.click("view:bench")
        self.assertEqual(self.texts(".reading .pv"), ["4,12", "4,10", "4,14", "4,08"])
        self.click("view:kut", "example:3", "example:1")
        self.assertEqual(self.texts(".readout strong")[0], "2,88")
        self.click("example:split")
        self.assertEqual(self.texts(".readout strong")[0], "—")
        self.click("mode:normal")
        self.assertEqual(self.texts(".readout strong")[0], "2,86")

    def test_two_pressures_after_gap(self):
        self.click("view:kut")
        readings = ".pump .reading strong"
        before = self.texts(readings)
        self.click("mode:gap")
        self.assertIn("Нет данных ПЛК", self.texts("header")[0])
        self.assertEqual(self.texts(readings), ["—"] * 12)
        started = self.texts(".logrow time")[0]

        self.click("mode:recovery")
        self.assertIn("ПЛК на связи", self.texts("header")[0])
        self.assertIn("2 из 4", self.texts(".ribbon")[0])
        self.assertEqual(self.texts(".readout strong")[0], "2,78")
        expected = before.copy()
        expected[2::3] = ["2,78", "2,80", "—", "—"]
        self.assertEqual(self.texts(readings), expected)
        self.assertEqual(self.texts(".logrow time")[0], started)
        self.assertIn("51 с", self.texts(".logrow")[0])
        self.click("chart:kut")
        self.assertEqual(self.texts("[data-read]")[0], "2,78")
        self.page.evaluate("showAt(30)")
        self.assertEqual(self.texts("[data-read]"), ["—"] * 6)

        self.click("view:bench")
        self.assertEqual(self.texts(".reading .pv"), ["4,12", "4,10", "4,14", "4,08"])
        self.click("view:kut", "mode:gap")
        self.assertEqual(self.texts(readings), ["—"] * 12)
        self.click("mode:normal")
        self.assertEqual(self.texts(readings), before)

    def test_one_pressure_has_a_source_and_no_cross_check(self):
        self.click("view:kut")
        expected = self.texts(".reading strong")
        expected[2::3] = ["2,86", "—", "—", "—"]
        self.click("mode:gap", "mode:recovery", "mode:single")
        self.assertEqual(self.texts(".readout small")[0], "Давление · датчик № 1")
        self.assertEqual(self.texts(".readout strong.warm"), ["2,86"])
        self.assertEqual(self.texts(".reading strong"), expected)
        self.assertIn("только датчик № 1", self.texts(".ribbon")[0])
        self.assertIn("ПЛК на связи", self.texts("header")[0])
        self.click("view:bench")
        self.assertEqual(self.texts(".reading .pv"), ["4,12", "4,10", "4,14", "4,08"])
        self.click("view:kut", "mode:recovery")
        self.assertEqual(self.texts(".readout strong.pv"), ["2,78"])
        self.click("mode:single", "mode:gap")
        self.assertEqual(self.texts(".readout strong")[0], "—")
        self.assertEqual(self.texts(".reading .pv"), ["—"] * 4)

    def test_all_pressure_sensors_failed_but_plc_online(self):
        self.click("view:kut")
        expected = self.texts(".reading strong")
        expected[2::3] = ["—"] * 4
        self.click("mode:gap", "mode:recovery", "mode:single", "mode:sensorFault")
        self.assertEqual(self.texts(".reading strong"), expected)
        self.assertEqual(self.texts(".readout strong"), ["—", "1", "14 270"])
        self.assertEqual(self.texts(".readout strong.bad"), ["—"])
        self.assertEqual(self.page.locator("#target").input_value(), "3,0")
        header = self.texts("header")[0]
        self.assertIn("ПЛК на связи", header)
        self.assertIn("Отказ датчиков", header)
        self.assertNotIn("Аварий нет", header)
        self.click("view:all")
        self.assertEqual(self.texts(".head-pv strong"), ["—", "4,12"])
        self.click("view:diag")
        self.assertIn("GOOD", self.texts(".diagnostics article")[0])
        self.click("view:kut", "mode:single")
        self.assertEqual(self.texts(".readout strong.warm"), ["2,86"])

    def test_pressure_failure_event_preserves_setpoint_and_frequencies(self):
        self.click("view:kut", "mode:gap", "mode:recovery", "mode:single",
                   "mode:sensorFault", "alarms:kut", "filter:open")
        self.assertEqual(self.texts(".entry.active .tag"), ["Давление"])
        self.page.locator(".entry.active").click()
        self.assertEqual(self.texts("[data-read]")[:2], ["—", "3,00"])
        self.assertNotIn("—", self.texts("[data-read]")[2:])
        self.page.evaluate("showAt(0)")
        self.assertEqual(self.texts("[data-read]"), ["—", "3,00", "0,0", "34,2", "0,0", "0,0"])
        self.assertIn("Нет данных о давлении", self.texts(".gapnote")[0])
        self.assertNotIn("Нет", self.texts(".gapnote")[1])
        self.page.evaluate("showAt(61)")
        self.assertNotEqual(self.texts("[data-read]")[0], "—")

    def test_sensors_return_one_by_one_without_a_plc_outage(self):
        self.click("view:kut", "mode:gap", "mode:recovery", "mode:single", "mode:sensorFault")
        expected = self.texts(".reading strong")
        pressures = ["2,86", "2,88", "2,84", "2,90"]
        for n in (0, 1, 2, 3, 4, 2, 0):
            with self.subTest(restored=n):
                self.click(f"restore:{n}")
                expected[2::3] = pressures[:n] + ["—"] * (4 - n)
                self.assertEqual(self.texts(".reading strong"), expected)
                self.assertIn("ПЛК на связи", self.texts("header")[0])
                self.assertEqual(self.texts(".readout strong"), [
                    "2,86" if n else "—", "1", f"14 {270 + 10*n}"])
                self.assertEqual(self.page.locator("#target").input_value(), "3,0")
                if n:
                    self.assertIn("датчик № 1", self.texts(".readout small")[0])
                color = "bad" if n == 0 else "warm" if n == 1 else "pv"
                self.assertEqual(self.page.locator(".readout strong").first.get_attribute("class"), color)
                self.assertEqual("Аварий нет" in self.texts("header")[0], n == 4)
                if 0 < n < 4:
                    self.assertIn(f"{n} из 4", self.texts("header")[0])
                self.assertEqual(self.texts(".ribbon .seg [aria-pressed=true]"), [str(n)])
        self.click("restore:4", "view:bench")
        self.assertEqual(self.texts(".reading .pv"), ["4,12", "4,10", "4,14", "4,08"])
        self.click("view:kut", "mode:normal", "mode:gap", "mode:recovery", "mode:single", "mode:sensorFault")
        self.assertEqual(self.texts(".reading .pv"), ["—"] * 4)

    def test_restoration_history_keeps_pressure_gap_and_closes_warnings(self):
        self.click("view:kut", "mode:gap", "mode:recovery", "mode:single", "mode:sensorFault")
        started = self.texts(".logrow time")[0]
        for n in range(1, 5):
            self.click(f"restore:{n}", "alarms:kut")
            self.assertIn(started, self.page.locator(".entry", has_text="Отказ всех четырёх").inner_text())
            self.assertEqual(self.texts(".entry .tag").count("Давление"), n + 1)
            self.click("filter:open")
            self.assertEqual(self.texts(".entry.active .tag"), ["Давление"] if n < 4 else [])
            self.click("view:kut")
        self.click("alarms:kut")
        self.page.locator(".entry", has_text="Отказ всех четырёх").click()
        for ago in (100, 60, 33):
            self.page.evaluate("t => showAt(t)", ago)
            readings = self.texts("[data-read]")
            self.assertEqual(readings[:2], ["—", "3,00"])
            self.assertNotIn("—", readings[2:])
            self.assertNotIn("Нет", self.texts(".gapnote")[1])
        self.page.evaluate("showAt(32)")
        self.assertEqual(self.texts("[data-read]"), ["2,86", "3,00", "0,0", "34,2", "0,0", "0,0"])
        self.page.evaluate("showAt(101)")
        self.assertNotEqual(self.texts("[data-read]")[0], "—")

    def test_single_sensor_can_be_any_drive_and_can_read_zero(self):
        for number in range(1, 5):
            for value in (0, 2.86):
                actual = self.page.evaluate("""([number,value]) => {
                  const s=station('kut');
                  s.sensorBar=Array(4).fill(null);
                  s.sensorBar[number-1]=value;
                  return [soleSensor(s),headerPressure(s),s.pressure];
                }""", [number, value])
                self.assertEqual(actual, [number, value, 2.86])

    def test_unknowns_and_confirmed_zero_are_distinct(self):
        self.click("view:kut", "mode:idle")
        self.assertEqual(self.texts(".readout > div:nth-child(4) strong"), ["1"])
        self.assertEqual(self.texts(".pump:nth-child(2) .reading strong")[0], "0,0")
        self.assertIn("RUN выдан · 0 Гц", self.texts(".state")[1])
        self.click("view:bench", "mode:partial")
        self.assertEqual(self.texts(".readout strong")[:4], ["—", "4,3", "—", "0"])
        self.assertNotIn("Аварий нет", self.page.locator("main").inner_text())
        self.click("view:charts")
        self.assertEqual(self.texts("[data-read]"), ["—", "4,30"] + ["—"] * 4)

    def test_membership_is_independent_of_running_and_link(self):
        off = "Исключён из каскада"
        self.assertEqual(self.texts(".membership"), [off, "В каскаде", off, off])
        self.click("mode:idle")
        self.assertEqual(self.texts(".membership")[1], "В каскаде")
        self.click("mode:manual")
        self.assertEqual(self.texts(".membership.violet"), [off] * 4)
        self.assertEqual(self.texts(".work .reading strong")[0], "35,0")
        self.click("mode:gap")
        self.assertEqual(self.texts(".membership.muted"), ["Участие в каскаде неизвестно"] * 4)
        self.click("view:bench", "mode:normal")
        self.assertEqual(self.texts(".membership"), ["В каскаде", "В каскаде", off, off])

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
            self.assertEqual(self.page.locator(".readout input").count(), 2)
        self.click("view:kut", "mode:manual", "run:4")
        self.assertIn("Пуск насоса 4", self.page.locator(".ribbon").inner_text())
        self.click("mode:gap")
        self.assertEqual(self.page.locator("input,.pump-line,.decision").count(), 0)
        self.click("mode:manual")
        self.assertEqual(self.page.locator(".decision").count(), 0)

    def test_all_three_entries_use_one_dialog(self):
        self.assertEqual(self.texts("h1"), ["Кут «Ошский»"])
        self.assertFalse(self.page.locator("#digits").count())
        self.assertEqual(self.texts(".readout small")[1:3], ["Уставка АВТО", "Частота ведомых"])
        for selector, typed, value, label, change in (
            ("#target", "3,20", "3,2", "Уставка АВТО", "3,0 → 3,2 бар"),
            ("#followers", "32.5", "32,5", "Частота ведомых", "30,0 → 32,5 Гц"),
            ("#pump-2", "37,0", "37,0", "Задание насоса 2", "35,0 → 37,0 Гц"),
        ):
            if selector == "#pump-2":
                self.click("mode:manual")
            field = self.page.locator(selector)
            self.page.locator(selector + " + .icon").click()
            self.page.keyboard.type(typed)
            self.assertEqual(self.texts(".ribbon .decision"), ["Задать", "Отмена"])
            self.assertIn(label, self.page.locator(".message").inner_text())
            self.assertEqual(self.texts(".message b"), [change])
            self.click("decide:ok")
            self.assertEqual(field.input_value(), value)
            self.assertIn(change, self.page.locator(".ribbon").inner_text())
            self.assertIn("ничего не отправлено", self.page.locator(".ribbon").inner_text())
        self.click("view:all")
        self.assertEqual(self.texts(".site .chunk b.teal"), ["3,20 бар", "4,30 бар"])
        self.click("view:kut", "chart:kut")
        self.assertEqual(self.texts('[data-read="1"]'), ["3,20"])
        self.assertIn("штатных трендов", self.page.locator("main header").inner_text())
        self.click("view:alarms")
        self.assertIn("штатного журнала", self.page.locator("main header").inner_text())

    def test_zero_setpoint_is_distinct_from_empty_or_missing(self):
        pressure = self.page.locator("#target")
        ok = self.page.locator('[data-do="decide:ok"]')
        for typed in ("0", "0,0", "0.00", "0,00"):
            pressure.fill("3,0")
            pressure.press("Enter")
            pressure.click()
            self.page.keyboard.type(typed)
            self.assertTrue(ok.is_enabled())
            self.assertEqual(self.texts(".message b"), ["3,0 → 0,0 бар"])
            pressure.press("Enter")
            self.assertEqual(pressure.input_value(), "0,0")
        pressure.fill("")
        self.assertTrue(ok.is_disabled())
        pressure.press("Escape")
        self.assertEqual(pressure.input_value(), "0,0")
        self.assertEqual(self.page.locator("#followers").input_value(), "30,0")
        self.click("view:all")
        self.assertEqual(self.texts(".site .chunk b.teal"), ["0,00 бар", "4,30 бар"])
        self.click("view:kut", "chart:kut")
        self.assertEqual(self.texts("[data-read]")[:2], ["2,86", "0,00"])
        self.page.locator(".plot").first.press("ArrowLeft")
        self.assertEqual(self.texts('[data-read="1"]'), ["3,00"])
        self.click("mode:gap", "view:kut")
        self.assertFalse(self.page.locator("input").count())
        self.assertEqual(self.texts(".readout strong")[1:3], ["—", "—"])
        self.click("mode:normal", "role:viewer")
        self.assertEqual(self.texts(".readout strong")[1:3], ["0,0", "30,0"])
        self.assertFalse(self.page.locator("input").count())

    def test_keyboard_cancel_and_draft_reset(self):
        for key, typed, expected in (("target", "3.20", "3,2"), ("target", "3,4", "3,4"),
                                     ("target", "11,90", "11,9"), ("followers", "32,50", "32,5")):
            field = self.page.locator("#" + key)
            field.click()
            self.page.keyboard.type(typed)
            self.assertEqual(field.input_value(), typed)
            self.assertTrue(field.evaluate("el => el.scrollWidth <= el.clientWidth+1"))
            self.page.keyboard.press("Enter")
            self.assertEqual(field.input_value(), expected)
        for key, draft, saved in (("target", "0", "11,9"), ("followers", "23", "32,5")):
            field = self.page.locator("#" + key)
            for away, back in (("view:bench", "view:kut"), ("mode:manual", "mode:normal"),
                               ("mode:gap", "mode:normal"), ("role:viewer", "role:operator")):
                field.fill(draft)
                self.click(away, back)
                self.assertEqual(field.input_value(), saved)
                self.assertFalse(self.texts(".decision"))
        self.page.reload()
        self.page.set_content(HTML)
        self.assertEqual(self.page.locator("#target").input_value(), "3,0")
        self.assertEqual(self.page.locator("#followers").input_value(), "30,0")

    def test_followers_are_independent_of_manual_actuals_and_other_site(self):
        before = self.texts(".reading strong")
        followers = self.page.locator("#followers")
        ok = self.page.locator('[data-do="decide:ok"]')
        self.page.locator("#target").fill("0")
        followers.fill("29,5")
        self.assertEqual(self.page.locator("#target").input_value(), "3,0")
        self.assertEqual(self.texts(".message b"), ["30,0 → 29,5 Гц"])
        self.click("decide:cancel")
        self.assertEqual(followers.input_value(), "30,0")
        for bad in ("0", "19,9", "31.01", "50,1", "100", "-20", "2e1", " "):
            followers.fill(bad)
            followers.press("Enter")
            self.assertTrue(ok.is_disabled())
            self.assertIn("20–50 Гц", self.page.locator(".message").inner_text())
        followers.press("Escape")
        self.assertEqual(followers.input_value(), "30,0")
        for typed in ("50", "20", "31.5"):
            followers.fill(typed)
            self.assertTrue(ok.is_enabled())
            ok.tap()
        self.assertEqual(followers.input_value(), "31,5")
        self.assertEqual(before, self.texts(".reading strong"))
        self.click("mode:manual")
        self.assertEqual(self.texts(".readout strong")[1:3], ["3,0", "31,5"])
        pump = self.page.locator("#pump-2")
        self.assertEqual(pump.input_value(), "35,0")
        pump.fill("10")
        pump.press("Enter")
        self.assertEqual(pump.input_value(), "10,0")
        self.click("mode:normal", "view:bench")
        self.assertEqual(followers.input_value(), "35,0")
        followers.fill("25")
        followers.press("Enter")
        self.page.locator("#target").fill("0")
        self.click("decide:ok", "mode:partial")
        self.assertFalse(self.page.locator(".readout input").count())
        self.assertEqual(self.texts(".readout strong")[1:3], ["0,0", "—"])
        self.click("chart:bench")
        self.assertEqual(self.texts('[data-read="1"]'), ["0,00"])
        self.page.locator(".plot").first.press("ArrowLeft")
        self.assertEqual(self.texts('[data-read="1"]'), ["4,30"])
        self.click("mode:normal", "view:kut")
        self.assertEqual(followers.input_value(), "31,5")
        self.assertEqual(self.page.locator("#target").input_value(), "3,0")
        self.click("view:bench")
        self.assertEqual(followers.input_value(), "25,0")
        self.assertEqual(self.page.locator("#target").input_value(), "0,0")

    def test_inline_inputs_and_no_command_side_effect(self):
        self.click("view:kut")
        pressure = self.page.locator("#target")
        ok = self.page.locator('[data-do="decide:ok"]')
        for bad in ("-1", "-0.1", " ", "0,01", "0,", "12", "4,24", "NaN", "2e0"):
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
