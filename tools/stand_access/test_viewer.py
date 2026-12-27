"""Only local TLS, disposable certificates and synthetic stations. No traffic to the office."""
import base64
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import ssl
import subprocess
import sys
import tempfile
import time
import unittest

import httpx
from playwright.sync_api import sync_playwright
from credentials import configure

ROOT = Path(__file__).resolve().parent


def frame(n):
    return dict(source='stand',time='12:34:%02d'%(n%60),age=500,counter=n,
                pressure=[274,1200],target=[320,2000],hz=[[0,2000],[321,1700],[0,2000],None])


class View(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp=tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        home=Path(tmp.name)
        cls.d=home/'secrets'
        ids=['s'+str(i) for i in range(1,11)]
        for i,name in enumerate(ids,1):
            configure(cls.d,'station',name,title='Стенд '+str(i).zfill(2))
        cls.password={}
        for who,ids in [('all',['*']),('west',['s1','s3','s7']),('local',['s3'])]:
            cls.password[who]=secrets.token_urlsafe(18)
            configure(cls.d,'password',who,stations=ids,password=cls.password[who])
        subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-noenc','-days','1',
                        '-subj','/CN=127.0.0.1','-addext','subjectAltName=IP:127.0.0.1',
                        '-keyout','tls.key','-out','tls.pem'],cwd=cls.d,check=True,capture_output=True)
        cls.ca=ssl.create_default_context(cafile=str(cls.d/'tls.pem'))
        proc=subprocess.Popen(['node','test_server.cjs',str(cls.d)],cwd=ROOT,stdout=subprocess.PIPE,text=True)
        cls.addClassCleanup(proc.stdout.close)
        cls.addClassCleanup(proc.wait)
        cls.addClassCleanup(proc.terminate)
        cls.base=proc.stdout.readline().strip()
        assert cls.base.startswith('https://127.0.0.1:')
        cls.testhome=home

    def client(self):
        http=httpx.Client(base_url=self.base,verify=self.ca,trust_env=False,timeout=10)
        self.addCleanup(http.close)
        return http

    def feed(self,http,station='s1',sample=None,when=None):
        key=(self.d/(station+'.key')).read_text()
        return http.post('/feed',headers={'Authorization':'Bearer '+key},
            json={'sent':int(time.time()*1000) if when is None else when,'frame':sample})

    def login(self,c,group):
        return c.post('/login',headers={'Origin':self.base},json=dict(group=group,password=self.password[group]))

    def test_01_permissions(self):
        c=self.client()
        self.assertEqual(c.get('/current/s1').status_code,401)
        self.assertEqual(c.get('/archive/s1/hour').status_code,401)
        self.assertEqual(c.post('/feed',json={}).status_code,401)
        self.assertEqual(c.post('/login',json={}).status_code,403)
        home=c.get('/').text
        self.assertFalse(any(p in home for p in self.password.values()))
        self.assertNotIn('Стенд 01',home)
        auth=self.login(c,'west')
        self.assertEqual(auth.status_code,204)
        for flag in ['Secure','HttpOnly','SameSite=Strict','Path=/']:
            self.assertTrue(flag in auth.headers['set-cookie'])
        self.assertEqual([s['id'] for s in c.get('/stations').json()],['s1','s3','s7'])
        self.assertEqual(c.get('/stations',headers={'X-Viewer-Group':'all'}).status_code,401)
        for path in ['/current/s2','/archive/s2/hour','/archive/s1/month','/current/s1/other','/access.json']:
            self.assertEqual(c.get(path).status_code,404)
        self.assertEqual(c.post('/feed',json={}).status_code,401)
        self.assertEqual(c.post('/start',headers={'Origin':self.base},json={}).status_code,404)
        self.assertEqual(c.post('/logout',headers={'Origin':self.base}).status_code,204)
        self.assertEqual(c.get('/stations').status_code,401)
        self.assertEqual(self.login(c,'local').status_code,204)
        self.assertEqual(len(c.get('/stations').json()),1)
        self.assertEqual(c.get('/current/s3').json(),{'frame':None})
        self.assertEqual(c.get('/current/s1').status_code,404)
        self.assertEqual(c.get('/archive/s1/days2').status_code,404)
        stamp=int(time.time()*1000)
        self.assertEqual(c.get('/samples/s1/'+str(stamp)).status_code,404)
        self.assertEqual(c.get('/samples/s3/'+str(stamp-172800000)).status_code,404)
        self.assertEqual(c.get('/samples/s3/'+str(stamp)).json()['rows'],[])

    def test_02_sender_and_archive(self):
        pc=self.client()
        f=frame(551)
        for wrong in [dict(f,source='other'),dict(f,extra=1),dict(f,hz=[0]),dict(f,age=15000)]:
            self.assertEqual(self.feed(pc,sample=wrong).status_code,400)
        self.assertEqual(self.feed(pc,sample=f,when=int(time.time()*1000)-16000).status_code,400)
        self.assertEqual(self.feed(pc,'s2',f).status_code,204)
        self.assertEqual(self.feed(pc,'s2',f).status_code,400)
        self.assertEqual(pc.get('/current/s2').status_code,401)
        self.assertEqual(self.login(pc,'all').status_code,204)
        self.assertEqual(len(pc.get('/stations').json()),10)
        self.assertEqual(pc.get('/current/s2').json()['frame']['counter'],551)
        self.assertIsNone(pc.get('/current/s3').json()['frame'])
        report=pc.get('/archive/s1/days2').json()
        self.assertTrue(280<len(report['points'])<=360)
        self.assertTrue(any('Перерыв' in e['event'] for e in report['events']))
        self.assertTrue(all(p['signals'][5] is None for p in report['points']))
        self.assertTrue(all(p['signals'][2][0]==0 for p in report['points']))
        self.assertEqual(pc.get('/archive/s3/day').json()['points'],[])

    def test_03_two_mobile_viewers(self):
        dst=os.environ.get('STAND_TEST_SCREENS')
        def shot(name):
            if dst:
                page.screenshot(path=str(Path(dst)/(name+'.png')),full_page=True)
        with sync_playwright() as pw:
            pub=subprocess.check_output(['openssl','x509','-pubkey','-noout','-in',str(self.d/'tls.pem')])
            der=subprocess.check_output(['openssl','pkey','-pubin','-outform','DER'],input=pub)
            # Pin this temporary loopback test key in the isolated test browser process.
            pin=base64.b64encode(hashlib.sha256(der).digest()).decode()
            browser=pw.chromium.launch(executable_path=shutil.which('chromium'),
                                         args=['--ignore-certificate-errors-spki-list='+pin])
            errors=[]
            def mobile(width):
                p=browser.new_page(is_mobile=True,has_touch=True,viewport=dict(width=width,height=790))
                p.set_default_timeout(7000)
                p.on('pageerror',lambda e:errors.append(e.name))
                p.on('request',lambda req:errors.append('outbound') if not req.url.startswith(self.base+'/') else None)
                return p
            page=mobile(390)
            page.goto(self.base)
            page.wait_for_selector('#gate')
            shot('login')
            page.fill('#password',secrets.token_urlsafe(16))
            page.tap('#enter')
            page.wait_for_selector('#err')
            page.fill('#password',self.password['all'])
            page.tap('#enter')
            page.wait_for_selector('#stationBox')
            self.assertEqual(page.locator('#station option').count(),10)
            pc=self.client()
            self.assertEqual(self.feed(pc,sample=frame(98)).status_code,204)
            page.get_by_text('Получена первая проба',exact=True).wait_for()
            self.assertTrue(page.is_hidden('#data'))
            self.assertEqual(self.feed(pc,sample=frame(105)).status_code,204)
            page.get_by_text('Станция на связи',exact=True).wait_for()
            self.assertEqual(page.inner_text('#pressure'),'2,74 бар')
            self.assertTrue(page.inner_text('#sourceStep').startswith('7 '))
            page.tap('[data-span="days2"]')
            page.wait_for_selector('#plot')
            self.assertIn('Макс.',page.inner_text('#range'))
            shot('snapshot')
            page.locator('#plot').tap(position={'x':143,'y':80})
            page.wait_for_selector('#values tr')
            self.assertIn(page.locator('#values tr').count(),range(66,71))
            self.assertEqual(page.inner_text('#units'),'бар')
            self.assertEqual(page.locator('#values tr').nth(0).locator('td').count(),3)
            self.assertTrue(page.evaluate("document.documentElement.scrollWidth<=innerWidth"))
            if dst:
                page.locator('#history').screenshot(path=str(Path(dst)/'detail.png'))
            page.select_option('#signal',index=5)
            page.get_by_text('Нет достоверных значений за этот период.',exact=True).wait_for()
            self.assertTrue(page.is_hidden('#detailBox'))
            self.assertEqual(page.text_content('#values'),'')
            page.select_option('#signal',index=0)
            page.wait_for_selector('#plot')
            page.select_option('#station','s3')
            page.get_by_text('Нет свежих данных',exact=True).wait_for()
            self.assertTrue(page.is_hidden('#data'))
            self.assertEqual(page.text_content('#pressure'),'')
            page.get_by_text('Нет достоверных значений за этот период.',exact=True).wait_for()
            second=mobile(320)
            second.goto(self.base+'/?group=west')
            second.fill('#password',self.password['west'])
            second.tap('#enter')
            second.wait_for_selector('#stationBox')
            self.assertEqual(second.locator('#station option').count(),3)
            self.assertTrue(second.evaluate("document.documentElement.scrollWidth<=innerWidth"))
            configure(self.d,'password','west',stations=['s1','s3','s7'],password=secrets.token_urlsafe(16))
            for target in (second,page):
                target.wait_for_selector('#gate')
                self.assertTrue(target.is_hidden('#data'))
                self.assertTrue(target.is_hidden('#history'))
            self.assertEqual(self.login(pc,'west').status_code,401)
            browser.close()
            self.assertEqual(errors,[])

    def test_04_office_fixture_over_https(self):
        sys.path.insert(0,str(ROOT.parent/'bench_phone'))
        import test_log as fixture
        log=self.d/'Server.log'
        before=fixture.NOW
        self.addCleanup(setattr,fixture,'NOW',before)
        fixture.NOW=fixture.datetime.now()
        data=fixture.series()
        log.write_bytes(data)
        js="""const [url,key,log]=process.argv.slice(1);
require('./sender.cjs').send(url,require('node:fs').readFileSync(key,'ascii'),log,performance.now()+6500);"""
        subprocess.run(['node','-e',js,self.base,str(self.d/'s6.key'),str(log)],
            cwd=ROOT,env={**os.environ,'NODE_EXTRA_CA_CERTS':str(self.d/'tls.pem')},check=True,timeout=12)
        self.assertEqual(log.read_bytes(),data)
        client=self.client()
        self.assertEqual(self.login(client,'all').status_code,204)
        current=client.get('/current/s6').json()['frame']
        self.assertEqual(current['counter'],5)
        self.assertEqual(current['target'][0],430)
        self.assertIsNone(current['hz'][2])
        rows=client.get('/archive/s6/hour').json()['points']
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]['signals'][3][0],320)
        self.assertIsNone(rows[0]['signals'][4])

    def test_05_station_added_and_login_limited(self):
        client=self.client()
        self.assertEqual(self.login(client,'all').status_code,204)
        configure(self.d,'station','s11',title='Стенд 11')
        self.assertEqual(client.get('/stations').status_code,401)
        self.assertEqual(self.login(client,'all').status_code,204)
        self.assertEqual(len(client.get('/stations').json()),11)
        self.assertEqual(self.login(client,'local').status_code,204)
        self.assertEqual(client.get('/archive/s11/hour').status_code,404)
        for _ in range(6):
            response=client.post('/login',headers={'Origin':self.base},
                                 json=dict(group='local',password=secrets.token_urlsafe(16)))
            self.assertEqual(response.status_code,401)
        self.assertEqual(self.login(client,'local').status_code,429)
        self.assertEqual(client.get('/current/s3').status_code,200)
