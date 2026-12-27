// Explicit 20-minute acceptance test for a single bench on the owner's HTTPS host.
// No listener, no remote instructions, no access to PLC, OPC or SCADA APIs.
'use strict';
const {readFileSync}=require('node:fs');
const {setTimeout:sleep}=require('node:timers/promises');
const {tail,decode}=require('../bench_phone/stand.cjs');
const {valid}=require('./data.cjs');

function fields(x){
  if(!x || x.source!=='stand')return null;
  const {source,time,counter,age,pressure,target,hz}=x;
  const clean={source,time,counter,age,pressure,target,hz};
  return valid(clean)?clean:null;
}

async function send(origin,key,log,until=performance.now()+1200000){
  const url=new URL(origin);
  if(url.protocol!=='https:' || url.origin!==origin || process.env.NODE_TLS_REJECT_UNAUTHORIZED==='0' ||
     !/^[A-Za-z0-9_-]{43}$/.test(key))throw Error('Check configuration');
  const options={redirect:'error',cache:'no-store'};
  const start=performance.now();
  const clock=await fetch(origin+'/clock',{...options,method:'HEAD',signal:AbortSignal.timeout(4500)});
  const base=Date.parse(clock.headers.get('date'));
  if(!clock.ok || !Number.isFinite(base) || performance.now()-start>=4500)throw Error('Server clock unavailable');
  const init=performance.now();
  let previous=null;
  while(performance.now()<until-5000){
    let frame=null;
    try{frame=fields(decode(tail(log),Date.now()));}catch{ /* Never reuse a previous value. */ }
    if((frame?.counter??null)!==previous){
      const response=await fetch(origin+'/feed',{...options,method:'POST',
        headers:{'Content-Type':'application/json',Authorization:'Bearer '+key},
        body:JSON.stringify({sent:base+Math.floor(performance.now()-init),frame}),
        signal:AbortSignal.timeout(4500)});
      await response.body?.cancel();
      if(response.status!==204)throw Error('Feed refused');
      previous=frame?.counter??null;
    }
    await sleep(750);
  }
}
if(require.main===module){
  const [mode,origin,keyfile,log]=process.argv.slice(2);
  if(mode!=='--bench-20min' || !log || process.env.NODE_OPTIONS || !process.stdout.isTTY){
    console.error('Для проверки откройте консоль и укажите режим, HTTPS-адрес, файл отправителя и журнал.');
    process.exitCode=2;
  }else{
    console.log('Стенд · проверка до 20 минут · остановить Ctrl+C');
    Promise.resolve().then(()=>send(origin,readFileSync(keyfile,'ascii').trim(),log)).catch(()=>{
      console.error('Отправка прервана. Проверьте журнал, доступ к серверу и привязку.');
      process.exitCode=1;
    }).finally(()=>console.log('Проверка завершена.'));
  }
}
module.exports={send,fields};
