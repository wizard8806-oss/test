"""Exercise the synthetic phone view. No listening socket, station or VM."""
import importlib.util
import shutil
import unittest

from build_oshsky_mobile_demo import build


class Package(unittest.TestCase):
    def test_standalone(self):
        html = build()
        self.assertIn("default-src 'none'", html)
        self.assertIn("script-src 'sha256-", html)
        self.assertNotIn("<script src=", html)
        self.assertIn("Учебные данные", html)
        self.assertIn('data-demo="true"', html)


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
        page = self.page = self.browser.new_page(viewport={"width": 390, "height": 844},
                                                 is_mobile=True, has_touch=True)
        self.addCleanup(page.close)
        self.errors = []
        page.on("pageerror", lambda err: self.errors.append(str(err)))
        page.on("request", lambda req: self.errors.append(req.resource_type))
        page.route("**/*", lambda route: route.abort())
        page.clock.install()
        page.set_content(build())
        page.clock.run_for(2200)
        self.assertTrue(page.locator("#live").is_visible())

    def tearDown(self):
        self.assertEqual(self.errors, [])

    def scenario(self, value, ms=1200):
        self.page.select_option("#scenario", value)
        self.page.clock.run_for(ms)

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
