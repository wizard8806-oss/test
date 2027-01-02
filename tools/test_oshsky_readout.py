"""Offline display replay. Use the multi-station HTML from the real handler.

Only the browser's fetch inputs are simulated. No HTTP listener or site data.
"""
from datetime import datetime, timezone
from pathlib import Path
import shutil
import subprocess
import unittest

from playwright.sync_api import sync_playwright

TOOLS = Path(__file__).resolve().parent
GET_PAGE = """
const {handler}=require('./server.cjs');
const host='lab.invalid';
const config=JSON.stringify({
 stations:{s1:{title:'Стенд',writer:Buffer.alloc(32).toString('base64url')}},
 groups:{all:{stations:'*',viewer:Buffer.alloc(32).toString('base64url'),
              salt:Buffer.alloc(16).toString('base64url')}}});
const serve=handler({config:()=>config,origin:'https:'+'//'+host,archive:{}});
serve({socket:{encrypted:true},headers:{host},method:'GET',url:'/'},
      {setHeader(){},writeHead(n){if(n!==200)throw Error(n)},end(x){process.stdout.write(x)}});
"""

MOCK = """() => {
  window.input=null;
  window.fetch=async (path)=>{
    if(path==='/stations')return Response.json([{id:'s1',title:'Стенд'}]);
    if(path==='/current/s1'){
      if(window.input==='down')throw new Error('offline');
      return Response.json({frame:window.input});
    }
    if(path==='/archive/s1/hour')return Response.json({events:[],points:[],from:0,until:3600000,step:60000});
    throw new Error('unexpected request');
  };
}"""


def sample(n, pressure=278, hz=(0, 348, 0, 0), *, age=0):
    def field(x):
        return None if x is None else [x, age]
    return dict(time=f"10:02:{n%60:02d}", counter=n, age=age,
                pressure=field(pressure), target=field(300), hz=list(map(field, hz)))


class Viewer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = subprocess.check_output(["node", "-e", GET_PAGE], text=True,
                                           cwd=TOOLS / "stand_access")
        driver = sync_playwright().start()
        cls.addClassCleanup(driver.stop)
        cls.browser = driver.chromium.launch(executable_path=shutil.which("chromium"))
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        p = self.browser.new_page(viewport={"width": 390, "height": 844}, offline=True)
        self.addCleanup(p.close)
        self.page = p
        self.errors = []
        p.on("pageerror", lambda e: self.errors.append(str(e)))
        p.on("request", lambda r: self.errors.append(r.url))
        p.route("**/*", lambda route: route.abort())
        p.clock.install(time=datetime(2027, 1, 2, 7, 0, tzinfo=timezone.utc))
        p.clock.pause_at(datetime(2027, 1, 2, 7, 1, tzinfo=timezone.utc))
        p.evaluate(MOCK)
        p.set_content(self.html)
        self.assertEqual(p.text_content("#title"), "Нет свежих данных")

    def tearDown(self):
        self.assertEqual(self.errors, [])

    def send(self, sample):
        self.page.evaluate("x=>window.input=x", sample)
        self.page.clock.run_for(1500)

    def ready(self):
        self.send(sample(1))
        self.assertTrue(self.page.is_hidden("#data"))
        self.send(sample(2))
        self.assertEqual(self.page.inner_text("#pressure"), "2,78 бар")

    def test_outage_partial_and_zero(self):
        self.ready()
        self.send(None)
        self.assertEqual(self.page.text_content("#pressure"), "")
        self.assertTrue(self.page.is_hidden("#data"))
        self.send(sample(3))
        self.assertTrue(self.page.is_hidden("#data"))
        for k in range(5):
            hz = (0, 348, 0, 0)[:k] + (None,)*(4-k)
            self.send(sample(4+k, 0 if k == 4 else None, hz))
            self.assertEqual(self.page.inner_text("#pressure"), "0,00 бар" if k == 4 else "Нет данных")
            lines = self.page.locator("#pumps .pump span:last-child").all_inner_texts()
            self.assertEqual(lines, ["0,0 Гц", "34,8 Гц", "0,0 Гц", "0,0 Гц"][:k]+["Нет данных"]*(4-k))
        self.send("down")
        self.assertEqual(self.page.inner_text("#title"), "Нет связи с сервером")
        self.assertTrue(self.page.is_hidden("#data"))
        self.assertEqual(self.page.text_content("#pumps"), "")

    def test_same_counter_does_not_refresh(self):
        self.ready()
        self.page.clock.run_for(14999)
        self.assertTrue(self.page.is_visible("#data"))
        self.page.clock.run_for(1)
        self.assertTrue(self.page.is_hidden("#data"))
        self.assertEqual(self.page.text_content("#pressure"), "")

    def test_independent_fields(self):
        self.ready()
        x = sample(3)
        x["pressure"][1] = 14000
        x["hz"][1][1] = 14500
        self.send(x)
        self.page.clock.run_for(500)
        self.assertEqual(self.page.inner_text("#pressure"), "2,78 бар")
        self.assertIn("Нет данных", self.page.locator(".pump").nth(1).inner_text())
        self.page.clock.run_for(500)
        self.assertEqual(self.page.inner_text("#pressure"), "Нет данных")
        self.assertEqual(self.page.inner_text("#title"), "Станция на связи")
        self.assertIn("0,0 Гц", self.page.locator(".pump").first.inner_text())

    def test_two_queued_frames_still_visible(self):
        self.ready()
        self.send(None)
        # The corresponding publications both predate the simulated disconnect.
        self.send(sample(3, 280, age=4000))
        self.assertTrue(self.page.is_hidden("#data"))
        self.send(sample(4, 282, age=4500))
        self.assertTrue(self.page.is_visible("#data"))
        self.assertEqual(self.page.inner_text("#pressure"), "2,82 бар")
