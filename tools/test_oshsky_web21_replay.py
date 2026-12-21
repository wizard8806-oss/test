"""Offline Edge replay using browser virtual time. No SCADA or network connection."""
from pathlib import Path
import subprocess
import sys
import shutil
from test_oshsky_web21_edge import SRC, EDGE


def run(out):
    out.mkdir(exist_ok=False)
    for name in ('GUARD.JS', 'VIEW.JS'):
        shutil.copyfile(SRC/name, out/name)
    html=(SRC/'INDEX.HTM').read_text(encoding='utf8')
    html=html.replace('TEST_ONLY · Просмотр','TEST_ONLY · Имитация времени')
    html=html.replace('</html>','<script src="OBS.JS"></script></html>')
    (out/'lab.htm').write_text(html, encoding='utf8')
    (out/'PAST.JS').write_text('',encoding='utf8')
    (out/'NOW.JS').write_text("""
{
 const ms=Date.now();
 if(!window.first)window.first=ms;
 const age=ms-window.first;
 const raw=age<8000?ms:age<143000?window.first+7000:ms;
 const stamp=t=>new Date(t+10800000).toISOString().slice(0,19).replace(/[^0-9]/g,'');
 const r=stamp(window.first),n=1+Math.floor((raw-window.first)/1000);
 snapshot([r,String(n),stamp(raw),'OK','3,8','430','AUTO','99','Резерв','Резерв','Резерв','Резерв','OK','END'+r+'/'+n]);
}
""",encoding='utf8')
    (out/'OBS.JS').write_text("""
let before=false,blocked=false, restored=[];
setInterval(()=>{
 const t=Date.now()-window.first;document.body.dataset.tick=Math.floor(t);
 if(t>2000&&t<8000&&!live.hidden)before=true;
 if(t>23500&&t<142000){
  if(!live.hidden||live.textContent||getComputedStyle(warning).visibility!=='visible')document.body.dataset.error='stale';
  else blocked=true;
 }
 if(t>143000&&!live.hidden&&restored.at(-1)!==gate.frame[1])restored.push(gate.frame[1]);
 document.body.dataset.progress=JSON.stringify([Math.floor(t),before,blocked,restored]);if(before&&blocked&&restored.length>=3) document.body.dataset.resumed=restored.slice(0,3).join(',');
},100);
""",encoding='utf8')
    args=[str(EDGE),'--headless=new','--no-first-run','--no-default-browser-check','--disable-extensions',
          '--disable-background-networking','--disable-sync','--host-resolver-rules=MAP * ~NOTFOUND',
          f'--user-data-dir={out/"profile"}','--window-size=580,860','--virtual-time-budget=154000',
          '--dump-dom',f'--screenshot={out/"resume.png"}',(out/'lab.htm').as_uri()]
    r=subprocess.run(args,capture_output=True,timeout=120,check=True)
    text=r.stdout.decode('utf8')
    body=text.split('<body',1)[1].split('>',1)[0]
    print(body)
    assert 'data-error' not in body and 'data-resumed' in body


if __name__=='__main__':
    run(Path(sys.argv[1]).resolve())
