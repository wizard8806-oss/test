"""Exercise real payloads from the Node sender with synthetic logs and an in-memory transport."""
import base64
import importlib.util
import json
import secrets
import shutil
import subprocess
import unittest

from build import build
from test_log import NOW, ROOT, series


def generate(code, count, tick, *, gap=False, bad=False, step=0):
    message = dict(code=code, raw=base64.b64encode(series((tick-12,tick-6,tick),good=0 if bad else 1)).decode(),
                   now=int(NOW.timestamp()*1000), seq=count, gap=gap, step=step)
    producer = """
    const x=JSON.parse(require('node:fs').readFileSync(0,'utf8'));
    const {session}=require('./publish.cjs');
    const s=session(Buffer.from(x.code,'hex'));
    const frame=x.gap?null:require('./stand.cjs').decode(Buffer.from(x.raw,'base64'), x.now);
    const text=s.seal({v:1,seq:x.seq,sent:x.now+x.step,frame});
    console.log(JSON.stringify({topic:s.topic,event:'message',message:text}));
    """
    obj = json.loads(subprocess.check_output(["node","-e",producer], input=json.dumps(message).encode(), cwd=ROOT))
    assert len(obj['message']) == 720
    return obj


@unittest.skipUnless(shutil.which("chromium") and importlib.util.find_spec("playwright")
                     and (ROOT/"node_modules/esbuild").is_dir(), "Run npm ci. Chromium and Playwright required")
class Phone(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright
        driver = sync_playwright().start()
        cls.addClassCleanup(driver.stop)
        cls.browser = driver.chromium.launch(executable_path=shutil.which("chromium"))
        cls.addClassCleanup(cls.browser.close)
        cls.html=build()

    def setUp(self):
        self.key=secrets.token_hex(16)
        self.errors=[]
        p=self.p=self.browser.new_page(is_mobile=True,has_touch=True,viewport=dict(width=360,height=780))
        self.addCleanup(p.close)
        p.route("**/*",lambda r:r.abort())
        p.on("request",lambda r:self.errors.append(r.resource_type))
        p.on("pageerror",lambda e:self.errors.append(str(e)))
        p.clock.install(time=NOW.timestamp()-1)
        p.clock.pause_at(NOW.timestamp())
        p.evaluate("""() => { window.EventSource=class {
          constructor(url) { this.url=url; window.feed=this; }
          close() { this.closed=true; }
        }; }""")
        p.set_content(self.html)
        p.fill('#key',self.key)
        p.tap('#connect')
        self.assertEqual(p.input_value("#key"),"")
        self.assertTrue(p.is_hidden("#data"))
        self.assertEqual(self.errors,[])

    def tearDown(self):
        self.assertEqual(self.errors,[])

    def deliver(self, msg):
        self.p.evaluate("msg=>window.feed.onmessage({data:JSON.stringify(msg)})",msg)

    def emit(self, count=1, tick=50, **kw):
        m=generate(self.key,count,tick,**kw)
        self.assertEqual(self.p.evaluate("window.feed.url"),'https://ntfy.sh/'+m['topic']+'/sse')
        self.deliver(m)
        return m

    def test_live_stale_recovery(self):
        p=self.p
        self.emit()
        self.assertTrue(p.is_hidden("#data"))
        p.clock.run_for(2300)
        self.emit(2,57,step=2300)
        self.assertEqual(p.inner_text('#count'),'57')
        self.assertTrue(p.is_visible('#data'))
        self.assertEqual(p.inner_text('#pressure'),'2,80 бар')
        self.assertEqual(p.inner_text('#target'),'4,30 бар')
        self.assertEqual(p.locator('.pump span:last-child').all_text_contents(),
                         ['0,0 Гц','32,0 Гц','Нет данных','Нет данных'])
        for w in (320,360,390,820):
            p.set_viewport_size(dict(width=w,height=730))
            self.assertEqual(p.evaluate("document.documentElement.scrollWidth"),w)
        p.clock.run_for(6500)
        self.assertEqual(p.text_content("#count"),"")
        self.assertTrue(p.is_hidden("#data"))
        self.emit(3,63,step=8800)
        self.assertFalse(p.is_visible("#data"))
        self.emit(4,69,step=8801,bad=True)
        self.assertTrue(p.is_visible("#data"))
        self.assertEqual(p.inner_text('#pressure'),'Нет данных')
        self.emit(5,75,step=8802,gap=True)
        self.assertTrue(p.is_hidden("#data"))

    def test_untrusted_outdated_duplicate(self):
        p=self.p
        real=self.emit()
        self.deliver(real)
        invalid=generate(self.key,2,57)
        bad=bytearray(base64.b64decode(invalid['message']))
        bad[30]^=1
        self.deliver(dict(invalid,message=base64.b64encode(bad).decode()))
        self.deliver(dict(generate(secrets.token_hex(16),3,63),topic=real['topic']))
        self.assertTrue(p.is_hidden("#data"))
        self.emit(4,70,step=-16000)
        self.assertIn('Время пробы',p.inner_text('#title'))
        self.assertFalse(p.is_visible('#data'))
        self.emit(5,72,step=1)
        self.emit(6,72,step=2)
        self.assertFalse(p.is_visible('#data'))

    def test_disconnect(self):
        p=self.p
        self.emit()
        self.emit(2,56,step=1)
        self.assertTrue(p.is_visible("#data"))
        p.tap('#leave')
        self.assertTrue(p.is_hidden("#data"))
        self.assertTrue(p.evaluate("window.feed.closed"))
        self.emit(3,63,step=2)
        self.assertEqual(p.text_content("#count"),"")
        self.assertEqual(p.input_value("#key"),"")

    def test_network_switch(self):
        p = self.p
        self.emit(1, 50)
        self.emit(2, 56, step=100)
        self.assertEqual(p.inner_text("#count"), "56")
        p.evaluate("window.oldStream=window.feed")
        p.context.set_offline(True)
        p.get_by_text("Телефон без сети", exact=True).wait_for(timeout=3000)
        self.assertTrue(p.evaluate("window.oldStream.closed"))
        self.assertTrue(p.is_hidden("#data"))
        p.context.set_offline(False)
        p.get_by_text("Подключение", exact=True).wait_for(timeout=3000)
        p.evaluate("msg=>window.oldStream.onmessage({data:JSON.stringify(msg)})",
                   generate(self.key, 3, 62, step=200))
        self.emit(4, 68, step=300)
        self.assertTrue(p.is_hidden("#data"))
        self.emit(5, 74, step=400)
        self.assertEqual(p.inner_text("#count"), "74")
        self.assertTrue(p.is_visible("#data"))

    def test_pair_must_still_be_fresh_at_delivery(self):
        # The oldest required map value is 9 seconds old in this fixture.
        p = self.p
        self.emit(1, 50)
        p.clock.run_for(6000)
        self.emit(2, 56, step=6000)
        self.assertTrue(p.is_hidden("#data"))
        p.clock.run_for(5500)
        self.emit(3, 62, step=11500)
        self.assertEqual(p.inner_text("#count"), "62")
        self.assertTrue(p.is_visible("#data"))


if __name__=='__main__':
    unittest.main()
