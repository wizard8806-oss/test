"""Offline cross-runtime tests. All device keys and frames are disposable fixtures."""
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from playwright.sync_api import sync_playwright
from personal import initialize, finish
from test_log import NOW, ROOT


def make_pair(folder):
    ephemeral = folder / 'trial.key'
    public = initialize(ephemeral)
    process = subprocess.run(['node', '-e', """
      const {bind}=require('./paired.cjs');
      console.log(bind(process.argv[1],process.argv[2]));
    """, public, str(folder/'viewer.key')], cwd=ROOT, check=True, capture_output=True, text=True)
    return ephemeral, process.stdout.strip()


def frames(pc, selection):
    fixture = """
    const {binding,pairedSession}=require('./paired.cjs');
    const s=pairedSession(binding(process.argv[1]),process.argv[2]);
    const base=Number(process.argv[3]);
    const data=Array.from({length:6},(_,i)=>{
      const frame=i===2?null:{v:1,source:'stand',time:'09:20:35',counter:100+i*7,age:900,
        pressure:null,target:[430,3000],hz:[null,null,null,null]};
      return {event:'message',topic:s.topic,message:s.seal({v:1,seq:i+1,sent:base+i*7000,frame})};
    });
    console.log(JSON.stringify(data));
    """
    return json.loads(subprocess.check_output(['node','-e',fixture,str(pc),selection,
                                              str(int(NOW.timestamp()*1000))],cwd=ROOT))


class Personal(unittest.TestCase):
    def test_private_output_and_provisioning(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)
            key,public=make_pair(path)
            with self.assertRaises(ValueError):
                finish(key,'incomplete',path/'bad.html')
            self.assertTrue(key.is_file())
            with self.assertRaises(ValueError):
                finish(key,public,ROOT/'unexpected.html')
            out=path/'phone.html'
            finish(key,public,out)
            self.assertFalse(key.exists())
            self.assertEqual(out.read_bytes().count((path/'viewer.key').read_bytes().hex().encode()),1)
            self.assertNotIn(b'__PERSONAL_ROOT__',out.read_bytes())
            self.assertNotIn(b'localStorage',out.read_bytes())

    def test_code_input_and_cross_network_recovery(self):
        with TemporaryDirectory() as tmp, sync_playwright() as pw:
            path=Path(tmp)
            key,public=make_pair(path)
            finish(key,public,path/'phone.html')
            other=path/'other'
            other.mkdir()
            make_pair(other)
            viewer=(path/'phone.html').read_text(encoding='utf-8')
            browser=pw.chromium.launch(executable_path=shutil.which('chromium'))
            page=browser.new_page(is_mobile=True,has_touch=True,viewport=dict(width=360,height=780))
            page.route('**/*',lambda route: route.abort())
            errors=[]
            page.on('request',lambda r: errors.append(r.resource_type))
            page.on('pageerror',lambda e: errors.append(type(e).__name__))
            page.clock.install(time=NOW.timestamp()-1)
            page.clock.pause_at(NOW.timestamp())
            page.evaluate("""()=>{window.EventSource=class{
              constructor(url){this.url=url;window.feed=this;}
              close(){this.closed=true;}
            }}""")
            page.set_content(viewer)
            def deliver(msg):
                page.evaluate('m=>window.feed.onmessage({data:JSON.stringify(m)})',msg)
            self.assertEqual(page.get_attribute('#key','inputmode'),'numeric')
            for width in (320,360,412):
                page.set_viewport_size(dict(width=width,height=740))
                self.assertEqual(page.evaluate('document.documentElement.scrollWidth'),width)
            for invalid in ('','1234','123456789','A1234567','1234-5678','F'*32):
                page.fill('#key',invalid)
                page.tap('#connect')
                self.assertTrue(page.is_visible('#pair'))
                self.assertFalse(page.evaluate('!!window.feed'))
            page.fill('#key','0012 3456')
            page.press('#key','Enter')
            self.assertEqual(page.input_value('#key'),'')
            self.assertTrue(page.is_hidden('#pair'))
            for file,code in ((other/'viewer.key','00123456'),(path/'viewer.key','00123457')):
                wrong=frames(file,code)
                deliver(wrong[0])
                deliver(wrong[1])
                self.assertTrue(page.is_hidden('#data'))
                self.assertEqual(page.inner_text('#title'),'Подключение')
            rows=frames(path/'viewer.key','00123456')
            self.assertTrue(page.evaluate("t=>window.feed.url==='https://ntfy.sh/'+t+'/sse'",rows[0]['topic']))
            for i,msg in enumerate(rows[:5]):
                if i: page.clock.run_for(7000)
                deliver(msg)
                self.assertEqual(page.is_visible('#data'),i in (1,4))
                if i in (1,4):
                    self.assertEqual(page.inner_text('#title'),'Стенд на связи')
                    self.assertEqual(page.inner_text('#target'),'4,30 бар')
                    self.assertEqual(page.inner_text('#pressure'),'Нет данных')
            page.context.set_offline(True)
            page.get_by_text('Телефон без сети',exact=True).wait_for(timeout=2500)
            self.assertTrue(page.is_hidden('#data'))
            page.context.set_offline(False)
            page.get_by_text('Подключение',exact=True).wait_for(timeout=2500)
            page.clock.run_for(7000)
            deliver(rows[5])
            self.assertTrue(page.is_hidden('#data'))
            page.tap('#leave')
            self.assertEqual(page.input_value('#key'),'')
            self.assertTrue(page.is_visible('#pair'))
            self.assertEqual(errors,[])
            browser.close()


if __name__=='__main__':
    unittest.main()
