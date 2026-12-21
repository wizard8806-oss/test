"""Offline Edge checks on recorded excerpts. No listening socket or project connection."""
import csv
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'assets/scada/oshsky-phone-web21'
EDGE = Path(os.environ['ProgramFiles(x86)']) / 'Microsoft/Edge/Application/msedge.exe'


def main(folder):
    folder.mkdir(exist_ok=False)
    for name in ('GUARD.JS', 'VIEW.JS'):
        shutil.copyfile(SRC/name, folder/name)
    rows = []
    for drive in range(1, 5):
        path = ROOT / f'docs/reports/oshsky-phone-view-21/drive{drive}.csv'
        with path.open(encoding='utf-8-sig') as f:
            for r in csv.DictReader(f):
                rows.append([int(r[k]) for k in ('observed_ms','run_id','seq','drive')] +
                            [float(r[k]) if r[k] else None for k in ('hz','amps','pressure_bar','accepted_bar')])
    # SQL readback, see phone21-recovery/points.png. Unread channels stay null.
    rows.extend([1797794369000,20261220214935,n,4,35,None,3.8,None] for n in range(1786,1796))
    rows.append([1797851523000,20261221135305,1140,4,0,None,3.8,None])
    rows.sort()
    (folder/'NOW.JS').write_text('',encoding='utf8')
    (folder/'PAST.JS').write_text('snapshot('+json.dumps(dict(at=1797851523994,rows=rows,
        events=[[1797793534969,4,'FAULT',9,1797793534969,1797793547922,None],[1797793715165,4,'FAULT',9,1797793715165,None,None],
                [1797851523994,4,"FAULT",9,1797851523994,1797851539011,None]]))+');',encoding='utf8')
    html=(SRC/'INDEX.HTM').read_text(encoding='utf8').replace('</html>', '<script src="TEST.JS"></script></html>')
    (folder/'case.htm').write_text(html,encoding='utf8')
    (folder/'TEST.JS').write_text("""
addEventListener('pageshow',()=>{
 const check=(yes,msg)=>{if(!yes)throw Error(msg)};
 const assertLayout=()=>check(document.documentElement.scrollWidth<=innerWidth,'overflow');
 check(rows.length>0,'archive');
 const dims=innerWidth+'x'+innerHeight;
 for(const n of [0,1,2,3]){tabs[n].click();assertLayout()}
 openPage(2);
 const pick=i=>$('events').querySelectorAll('button.card')[i].click();
 pick(0);
 const firstPos=pos;
 check(date(pos).includes('22:05:34')&&$('number').value.endsWith('/960'),'clock');
 check($('minute').textContent.includes('Неполная минута'),'minute');
 const atFault=()=>$('values').textContent.startsWith('ПЧ4')&&$('values').textContent.includes('0.0 Гц')&&pos===firstPos;
 check(atFault(),'first open');
 check($('episode').textContent.includes('Код 9')&&$('episode').textContent.includes('13.0 с'),'episode details');
 check($('episode').textContent.includes('квитировании'),'ack details');
 check($('episode').textContent.includes('проверка'),'archive time');
 $('drive').selectedIndex=0;$('drive').dispatchEvent(new Event('change'));
 check($('values').textContent.includes('48.0 Гц')&&pos===firstPos,'compare');
 check($('episode').textContent.includes('ПЧ4')&&$('episode').textContent.includes('график ПЧ1'),'compare label');
 tabs[2].click();pick(0);
 document.body.dataset.second=$('values').textContent;
 check(atFault(),'reopen wrong source');
 check(!warning.hidden,'missing warning in plot');
 tabs[2].click();check(!warning.hidden,'missing warning in list');
 check($('events').textContent.includes('Нет данных о квитировании'),'ack');
 check(!$('events').textContent.includes('Активно'),'stale alarm');
 pick(1);check(selection===1797793715165,'second event');
 openPage(2);pick(2);
 check(pos===1797851523000&&$('number').value.endsWith('/1140')&&$('values').textContent.includes('0.0 Гц'),'run 135305');
 move(1797794369000);
 for(let i=0;i<11;i++){
  $('number').selectedIndex=i;$('number').dispatchEvent(new Event('change'));
  check($('number').value.endsWith('/'+(1785+i)),'same timestamp '+i);
 }
 const savedRows=rows;
 rows=rows.filter(r=>!(r[2]===1795&&r[3]===4));graph();
 check($('number').selectedIndex===-1&&$('values').textContent.includes('другую пробу'),'silent substitution');
 rows=savedRows;graph();
 $('drive').selectedIndex=0;$('atEvent').click();
 check(pos===1797851523000&&$('drive').selectedIndex===3,'back to fault');
 $('backEvents').click();check(page===2,'archive navigation');
 openPage(3);
 const stored=feed;feed=[];graph();check(!$('values').textContent&&!$('number').options.length,'eviction');
 feed=[[1,0,'PRESSURE',0,firstPos,null,null]];openPage(2);pick(0);
 check($('episode').textContent.includes('Станция')&&!$('episode').textContent.includes('ПЧ0'),'station');
 feed=stored;
 tabs[2].click();pick(0);
 const text=()=>$('values').textContent;
 for(const [seq,expected] of [[915,'— Гц'],[930,'0.0 Гц'],[932,'35.0 Гц'],[1545,'35.0 Гц'],[1784,'35.0 Гц']]){
  const r=rows.find(x=>x[2]===seq&&x[3]===4);move(r[0]);
  check(text().includes(expected),'sample '+seq);
  if(seq===932)check(text().includes('— бар'),'pressure');
  if(seq===915){$('drive').selectedIndex=2;graph();check(text().includes('0.0 Гц')&&pos===r[0],'P3');$('drive').selectedIndex=3}
  if(seq>=1545){move(pos+(seq===1545?7000:5000));check(text().includes('Нет замера'),'gap')}
 }
 const orig=Date.now;
 const start=Date.UTC(2026,11,21,7,0,0);
 let tm=start;
 Date.now=()=>tm;
 const send=(n,flag='OK')=>{
  const stamp=date(tm).slice(0,19).replace(/[^0-9]/g,'');
  const run='20261221100000';
  const f=[run,''+n,stamp,'OK','3,8','420','AUTO','99','1','2','3','4',flag,'END'+run+'/'+n];
  gate.accept(f,gate.epoch,tm,performance.now());show();
 };
 openPage(0);send(1);check(live.hidden,'first frame');tm+=1000;send(2);
 check(!live.hidden&&live.textContent.includes('нет данных'),'CSQ');
 for(const n of [0,1,2,3]){
  openPage(n);check($('sample').textContent.includes('№2'),'missing heartbeat '+n);
  document.body.style.fontSize='21px';assertLayout();document.body.style.fontSize='';
 }
 openPage(0);live.querySelectorAll('button')[0].click();
 check(!$('events').querySelector('.card'),'filter drive');
 tabs[2].click();check($('events').querySelector('.card'),'reset filter');
 openPage(0);
 tm+=14000;show();check(!live.hidden,'14');
 tm+=1000;show();check(live.hidden&&!live.textContent,'15');
 check(!$('sample').textContent,'stale header');tm+=120000;show();check(live.hidden,'135');
 tm+=1000;send(3);check(live.hidden,'single fresh frame after silence');
 for(const [n,flag] of [[4,'PRESS'],[5,'FAULT4'],[6,'LINK4'],[7,'RADIO']]){
  tm+=1000;send(n,flag);check(!live.hidden,'resume');
  check(live.textContent.includes(({PRESS:'— бар',FAULT4:'Код 9',LINK4:'Нет данных',RADIO:'нет данных'})[flag]),flag);
 }
 window.onpagehide();window.onpageshow();check(live.hidden,'pageshow');
 tm+=1000;send(8);check(live.hidden,'resume one');tm+=1000;send(9);check(!live.hidden,'resume two');
 if(location.hash.startsWith('#age')){
  const age=Number(location.hash.slice(4));
  tm+=age*1000;
  openPage(0);show();
  check(live.hidden===(age>=15),'cutoff');
  check(age<15?$('sample').textContent.includes('14 с'):!live.textContent,'shown age');
  document.querySelector('header small').textContent='TEST_ONLY · пауза '+age+' с';
  assertLayout();setTimeout(()=>{
   check((getComputedStyle(warning).visibility==='visible')===(age>=15),'warning visibility');
   check((!live.hidden&&getComputedStyle(live).visibility==='visible')===(age<15),'frame visibility');
   parent.postMessage(dims,'*');
  },250);return;
 }
 Date.now=orig;gate.reset();openPage(3);
 const [id,drive]=location.hash.slice(1).split('-').map(Number);
 const run=id===1140?20261221135305:20261220214935;
 function verify1140(latest){
  const stamp=latest?1797851523994:1797793715165;
  check(selection===stamp&&pos===Math.floor(stamp/1000)*1000,'event and second');
  check($('number').value===(latest?'20261221135305':'20261220214935')+'/1140','series');
  check($('drive').selectedIndex===3&&$('episode').textContent.includes(String(stamp)),'event and drive');
  const value=$('values').textContent;
  check(value.includes(latest?'0.0 Гц / — А / 3.8 бар / — бар':'4.3 бар'),'series values');
 }
 if(id===1140){
  for(const i of [2,1,2]){openPage(2);pick(i);verify1140(i===2)}
  const old=rows.find(x=>x[1]===20261220214935&&x[2]===1140&&x[3]===4);
  move(old[0]);
  let rejected=false;
  try{verify1140(true)}catch(e){rejected=e.message==='event and second'}
  check(rejected,'wrong series accepted');
  openPage(2);pick(2);verify1140(true);
 }
 const r=rows.find(x=>x[1]===run&&x[2]===id&&x[3]===drive);
 $('drive').selectedIndex=drive-1;center=r[0];move(center+(id===1545?7000:0));
 if(id===960&&drive===4){tabs[2].click();pick(0);check(atFault(),'repeat')}
 document.querySelector('header small').textContent='Запись · TEST_ONLY';
 assertLayout();$('history').scrollIntoView({block:'start'});if(innerHeight<500)window.scrollTo(0,document.body.scrollHeight);
 if(id===1140)verify1140(true);
 document.body.dataset.passed=dims;parent.postMessage(dims,'*');
});
""",encoding='utf8')
    for width,height,case in [(360,640,'age14'),(360,640,'age15'),(390,844,'age16'),(390,844,'age123'),
                              (360,640,'915-4'),(390,844,'915-3'),(640,360,'930-4'),(844,390,'932-4'),
                              (390,844,'1545-4'),(390,844,'932-4'),(390,844,'930-4'),(390,844,'960-1'),(390,844,'960-4'),(390,844,'1140-4'),(390,844,'1785-4')]:
        dims=f'{width}x{height}'
        name=f'{dims}-{case}'
        if len(sys.argv)>2 and name not in sys.argv[2:]:
            continue
        (folder/'frame.htm').write_text(f"""<!doctype html><body style="margin:0;background:#0d1b26">
<script src="FRAME.JS"></script><iframe style="display:block;border:0" width="{width}" height="{height}" src="case.htm#{case}"></iframe></body>""",encoding='utf8')
        (folder/'FRAME.JS').write_text("onmessage=e=>{if(e.source===document.querySelector('iframe').contentWindow)document.body.dataset.passed=e.data}",encoding='utf8')
        profile=folder/('profile-'+name)
        args=[str(EDGE),'--headless=new','--no-first-run','--no-default-browser-check','--disable-extensions',
              '--disable-gpu','--disable-background-networking','--disable-sync','--force-device-scale-factor=1',
              '--host-resolver-rules=MAP * ~NOTFOUND',f'--user-data-dir={profile}',
              f'--window-size={width},{height}','--hide-scrollbars','--virtual-time-budget=500' if case.startswith('age') else '--virtual-time-budget=1500',
              '--dump-dom',f'--screenshot={folder/(name+".png")}',(folder/'frame.htm').as_uri()]
        r=subprocess.run(args,capture_output=True,timeout=180)
        dom=r.stdout.decode('utf-8','replace')
        ok=f'data-passed="{dims}"' in dom
        print(name,r.returncode,ok,flush=True)
        if not ok:
            (folder/(name+'.log')).write_text(dom+'\n'+r.stderr.decode('utf8','replace'),encoding='utf8')
            raise ValueError(name)


if __name__ == '__main__':
    main(Path(sys.argv[1]).resolve())
