// Stand-only, bounded proof. No listener, no incoming commands and no retained secret.
'use strict';
const crypto = require('node:crypto');
const {setTimeout:sleep} = require('node:timers/promises');
const {decode,tail} = require('./stand.cjs');
const AAD = Buffer.from('stand-phone/v1');
const BASE = 'https://ntfy.sh/';
const WINDOW = 20*60*1000;

function session(secret) {
  const material = Buffer.from(crypto.hkdfSync('sha256',secret,Buffer.alloc(0),AAD,48));
  const topic = material.subarray(0,16).toString('hex');
  const key = material.subarray(16);
  function seal(data) {
    const text = Buffer.from(JSON.stringify(data));
    if (text.length > 512) throw Error('Unexpected packet');
    const nonce = crypto.randomBytes(12);
    const cipher = crypto.createCipheriv('aes-256-gcm',key,nonce);
    cipher.setAAD(AAD);
    const padded = Buffer.alloc(512,0x20);
    text.copy(padded);
    return Buffer.concat([nonce,cipher.update(padded),cipher.final(),cipher.getAuthTag()]).toString('base64');
  }
  return {topic,seal};
}

// The office clock may use an incorrect time zone. Measure record ages on
// the source PC, sign the transmission time in UTC based on the HTTPS clock.
async function send(file,link,transport=fetch,report=console.log) {
  const initial = performance.now();
  const check=await transport(BASE+'v1/health',{
    cache:'no-store',redirect:'error',signal:AbortSignal.timeout(6500)
  });
  const base=Date.parse(check.headers.get('date'));
  await check.body?.cancel();
  if(!check.ok || !Number.isFinite(base) || performance.now()-initial>5000)throw Error('Service clock unavailable');
  const origin=performance.now();
  let last=null, seq=0, failures=0, next=origin;
  const until=initial+WINDOW;
  while (performance.now()<until-6000 && seq<200) {
    const mark=performance.now();
    if (mark<next) {await sleep(Math.min(next-mark,1000));continue;}
    let frame;
    try { frame=decode(tail(file),Date.now()); } catch { frame=null; }
    if (frame && last?.counter===frame.counter) {await sleep(750);continue;}
    if (!frame && !last) {
      if(!seq && mark-origin>30000)throw Error('No fresh samples');
      await sleep(1000);continue;
    }
    const view=frame && {
      v:1,source:'stand',counter:frame.counter,time:frame.time,age:frame.age,
      pressure:frame.pressure,target:frame.target,hz:frame.hz
    };
    const message=link.seal({v:1,seq:++seq,sent:base+Math.floor(mark-origin),frame:view});
    next=mark+6000;
    try {
      const r=await transport(BASE+link.topic,{
        method:'POST',body:message,redirect:'error',signal:AbortSignal.timeout(5000),
        headers:{'Content-Type':'text/plain','X-Cache':'no','X-Firebase':'no'}
      });
      // Never interpret any response as instructions.
      await r.body?.cancel();
      if(r.status>=400 && r.status<500)throw Error('Rejected');
      if(!r.ok)throw Error('Transient');
      failures=0; last=frame;
      report('Передано',seq,frame?'Счётчик '+frame.counter:'Нет свежих данных');
    } catch (e) {
      if(e.message==='Rejected' || ++failures>=3)throw Error('Stopped');
      report('Нет подтверждения доставки в сервис');
    }
  }
}

if (require.main===module) {
  if (process.argv.length!==4 || process.argv[2]!=='--live-20min' ||
      !process.stdout.isTTY || process.env.NODE_TLS_REJECT_UNAUTHORIZED==='0') {
    console.error('Требуется отдельная консоль, проверка TLS и явный запуск сеанса.');
    process.exitCode=1;
  } else {
    const secret=crypto.randomBytes(16);
    const link=session(secret);
    console.log('СТЕНД · ТОЛЬКО ПРОСМОТР · до 20 минут · остановить Ctrl+C');
    console.log('Введите код на телефоне. Не присылайте его в чат.');
    console.log(secret.toString('hex').toUpperCase().match(/..../g).join(' '));
    secret.fill(0);
    // One status line keeps the pairing code in view without printing it again.
    const update=(...args)=>process.stdout.write('\r'+args.join(' ').padEnd(64));
    send(process.argv[3],link,fetch,update).catch(()=>{
      console.error('\nПередача остановлена. Проверьте журнал стенда, доступность сервиса и время.');
      process.exitCode=1;
    }).finally(()=>console.log('\nСеанс завершён.'));
  }
}
module.exports={session,send};
