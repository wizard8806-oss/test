"""Offline exercises for the phone view. Use the same browser as station_comparison."""
import importlib.util
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import station_comparison as sc


class Build(unittest.TestCase):
    def test_standalone_only(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "demo.html"
            cmd = [sys.executable, "-B", sc.__file__, "--phone", target]
            bad = subprocess.run(cmd + ["--kits", sc.UI / "kits.json"], capture_output=True)
            self.assertEqual(bad.returncode, 2)
            self.assertFalse(target.exists())
            subprocess.run(cmd, check=True)
            self.assertEqual(target.read_text(encoding="utf-8"), sc.phone())
            self.assertIn("connect-src 'none'", sc.phone())
            self.assertNotIn("demo-m01", sc.phone())
            self.assertNotEqual(subprocess.run(cmd, capture_output=True).returncode, 0)


@unittest.skipUnless(shutil.which("chromium") and importlib.util.find_spec("playwright"),
                     "Chromium and Playwright required")
class Phone(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        driver = sync_playwright().start()
        cls.addClassCleanup(driver.stop)
        cls.browser = driver.chromium.launch(executable_path=shutil.which("chromium"))
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        p = self.page = self.browser.new_page(viewport={"width": 390, "height": 844},
                                              has_touch=True, is_mobile=True, reduced_motion="reduce")
        self.addCleanup(p.close)
        self.errors = []
        p.on("pageerror", lambda error: self.errors.append(str(error)))
        p.on("console", lambda msg: self.errors.append(msg.text)
             if msg.type in ("error", "warning") else None)
        p.on("request", lambda r: self.errors.append(r.url))
        p.set_default_timeout(2500)
        p.set_content(sc.phone())

    def tearDown(self):
        self.assertFalse(self.errors)

    def scenario(self, key):
        self.page.tap("#examples")
        self.page.tap("[data-example=" + key + "]")

    def test_small_screens(self):
        p = self.page
        for width, height in [(320,568), (360,640), (375,667), (390,844), (430,932),
                              (768,1024), (1366,768)]:
            with self.subTest(width=width):
                p.set_viewport_size({"width":width,"height":height})
                self.assertTrue(p.evaluate("document.documentElement.scrollWidth <= innerWidth"))
                self.assertTrue(p.evaluate("""document.querySelector('[data-pump="4"]').getBoundingClientRect().bottom
                    <= document.querySelector('nav').getBoundingClientRect().top"""))
                self.assertIn("Учебные данные", p.inner_text(".training"))

    def test_one_missing_drive_and_archive(self):
        p = self.page
        self.assertIn("48,0", p.inner_text('[data-pump="1"]'))
        self.assertNotIn("0,0", p.inner_text('[data-pump="4"]'))
        p.tap('[data-pump="4"]')
        self.assertIn("Нет данных", p.inner_text("#sheet"))
        self.assertIn("Архив", p.inner_text("#sheet"))
        p.tap("dialog .action")
        self.assertIn("Нет данных", p.inner_text(".reading"))
        for _ in range(3):
            p.press("#minute", "ArrowLeft")
        self.assertIn("35,0 Гц", p.inner_text(".reading"))
        self.assertIn("14:32", p.inner_text(".reading"))
        self.scenario("back")
        p.tap('nav [data-view="log"]')
        self.assertEqual(p.locator("article").count(), 2)
        p.tap("article .action")
        self.assertIn("0,0 Гц", p.inner_text(".reading"))
        p.press("#minute", "ArrowLeft")
        self.assertIn("Нет данных", p.inner_text(".reading"))
        self.assertEqual(p.locator(".curve").get_attribute("d").count("M"), 2)

    def test_repeat_fault_and_selected_history(self):
        p = self.page
        for width, height in [(360, 640), (390, 844)]:
            with self.subTest(width=width):
                p.set_viewport_size({"width": width, "height": height})
                self.scenario("repeat")
                self.assertIn("Код 9", p.inner_text('[data-pump="4"]'))
                p.tap(".banner")
                p.tap("dialog [data-view=log]")
                self.assertIn("14:34:47", p.inner_text(".alarmNow"))
                self.assertNotIn("Завершена", p.inner_text(".alarmNow"))
                self.assertIn("14:16:13", p.inner_text(".episode"))
                self.assertIn("Нет данных о квитировании", p.inner_text(".episode"))
                p.tap('article [data-past="1"]')
                self.assertIn("14:34:47", p.inner_text(".liveAlert"))
                self.assertIn("14:16:00", p.inner_text("#reading"))
                self.assertIn("0,0 Гц", p.inner_text("#reading"))
                self.assertIn("14:01:00–14:31:00", p.get_attribute(".timing", "aria-label"))
                self.assertTrue(p.evaluate("""document.documentElement.scrollWidth <= innerWidth &&
                  [...document.querySelectorAll('main button')].every(b=>
                    b.getBoundingClientRect().bottom <= document.querySelector('nav').getBoundingClientRect().top)
                """))
                p.tap('[data-step="-1"]')
                self.assertIn("14:15:59", p.inner_text("#reading"))
                self.assertNotIn("0,0 Гц", p.inner_text("#reading"))
                p.tap('[data-seek="855"]')
                self.assertIn("Нет данных", p.inner_text("#reading"))
                self.assertFalse(p.is_visible("#cursorDot"))
                self.assertEqual(p.get_attribute(".curve", "d").count("M"), 2)
                for channel, value in [("amps4", "Нет данных"), ("hz3", "0,0 Гц"),
                                       ("accepted", "4,3 бар"), ("pressure", "бар")]:
                    p.select_option("#metric", channel)
                    self.assertIn("14:14:15", p.inner_text("#reading"))
                    self.assertIn(value, p.inner_text("#reading"))
                p.select_option("#metric", "hz4")
                p.press("#seconds", "ArrowLeft")
                self.assertTrue(p.is_visible("#cursorDot"))
                p.tap(".period button")
                self.assertIn("14:05:00–14:35:00", p.get_attribute(".timing", "aria-label"))
                p.tap('[data-seek="2087"]')
                self.assertIn("14:34:47", p.inner_text("#reading"))
                p.tap(".liveAlert")
                self.assertIn("14:16:00", p.inner_text(".episode"))

    def test_plc_radio_and_pressure_are_independent(self):
        p = self.page
        self.scenario("plc")
        self.assertIn("19 с", p.inner_text(".channels"))
        self.assertIn("11,9 В", p.inner_text(".channels"))
        self.assertNotIn("48,0", p.inner_text(".pumps"))
        self.assertEqual(p.inner_text("#sp"), "—")
        p.select_option("#station", "bench")
        self.assertIn("Стоп", p.inner_text(".banner"))
        self.assertEqual(p.inner_text(".pumps").count("Не подключён"), 3)
        self.assertNotIn("11,9", p.inner_text("main"))
        self.scenario("radio")
        self.assertIn("48,0", p.inner_text(".pumps"))
        p.tap(".channels")
        self.assertIn("Нет ответа", p.inner_text("main"))
        self.assertNotIn("4G", p.inner_text("main"))
        self.assertNotIn("11,9", p.inner_text("main"))
        self.scenario("sensor")
        self.assertNotIn("3,8", p.inner_text("#pv"))
        self.assertIn("4,3", p.inner_text("#sp"))
        self.assertIn("48,0", p.inner_text(".pumps"))

    def test_phone_offline_blocks_both_sites(self):
        p = self.page
        self.scenario("offline")
        for site in ("site", "bench"):
            p.select_option("#station", site)
            for view in ("main","link","plot","log"):
                p.tap("nav [data-view=" + view + "]")
                self.assertIn("Сервер недоступен", p.inner_text("main"))
                self.assertEqual(p.locator(".pump,.plot,.channels,article,dl,.metrics").count(),0)
        self.scenario("back")
        self.assertIn("снова отвечает", p.inner_text(".banner"))


if __name__ == "__main__":
    unittest.main()
