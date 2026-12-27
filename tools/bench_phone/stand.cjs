// Offline decoder of the existing MasterOPC log. Never opens OPC or Modbus.
'use strict';
const fs = require('node:fs');
const {setTimeout:sleep} = require('node:timers/promises');
const WINDOW = 15000;
const MAX = 1024 * 1024;

function tail(file) {
  const fd = fs.openSync(file, 'r');
  try {
    const stat = fs.fstatSync(fd);
    if (!stat.isFile()) throw Error('Regular log required');
    const size = Math.min(MAX, stat.size);
    const buffer = Buffer.alloc(size);
    const got = fs.readSync(fd, buffer, 0, size, stat.size - size);
    return buffer.subarray(0, got);
  } finally { fs.closeSync(fd); }
}

function lines(buffer) {
  const offset = buffer.indexOf(Buffer.from([91, 0]));
  const value = offset >= 0
    ? buffer.toString('utf16le', offset)
    : buffer.includes(Buffer.from('Стенд')) ? buffer.toString('utf8')
      : new TextDecoder('windows-1251').decode(buffer);
  const rows = value.replace(/^\uFEFF/, '').split(/\r?\n/);
  rows.pop(); // Last record may be in the middle of a write.
  return rows;
}

function crcOk(bytes) {
  let crc = 65535;
  for (const b of bytes) {
    crc ^= b;
    for (let k = 0; k < 8; k++) crc = (crc >>> 1) ^ (crc & 1 ? 0xa001 : 0);
  }
  return crc === 0;
}

function inspect(buffer, now) {
  // Never share an outstanding request between stations, log snapshots or errors.
  const reg = new Map(), beats = [];
  let pending = null, last = 0;
  let seen = false, future = false, interrupted = false;
  for (const line of lines(buffer)) {
    const row = /^\[(\d\d)-(\d\d)-(\d{4}) (\d\d):(\d\d):(\d\d)\.(\d{3})\]\s+(\w+)\s*:\s*Стенд(?=[:.])(.+)$/.exec(line);
    if (!row) continue;
    const [,d,m,y,h,i,s,f,kind,body] = row;
    const at = new Date(+y, m-1, +d, +h, +i, +s, +f).getTime();
    if (!Number.isFinite(at) || at < now-50000) continue;
    if (at > now) { future = true; continue; }
    seen = true;
    if (kind === 'ERR' || at < last) {
      pending = null; beats.length = 0; reg.clear();
      interrupted = true;
    }
    last = at;
    if (kind === 'ERR' || !/ (Tx|Rx):/.test(body)) continue;
    const q = pending;
    pending = null;
    const msg = body.length <= 2048 && /^(?:::?|\.)Device1:.*? (Tx|Rx): \[(\d+)\] ([\da-fA-F ]+)$/.exec(body);
    if (!msg) continue;
    const hex = msg[3].replace(/ /g,'');
    if (hex.length !== +msg[2]*2 || hex.length > 510) continue;
    const packet = Buffer.from(hex, 'hex');
    if (packet[0] !== 1 || packet[1] !== 3 || !crcOk(packet)) continue;
    if (msg[1] === 'Tx') {
      if (packet.length !== 8) continue;
      const count = packet.readUInt16BE(4);
      if (count > 0 && count <= 125) pending = {at, count, start:packet.readUInt16BE(2)};
    } else if (q && at >= q.at && at-q.at <= 10000 &&
               packet[2] === q.count*2 && packet.length === 5+q.count*2) {
      for (let j=0; j<q.count; j++) {
        const r = q.start+j, value = packet.readUInt16BE(3+j*2);
        if (r === 2840) {
          const prev = beats.at(-1);
          if (prev && (at-prev.at >= WINDOW || ((value-prev.value)&65535)>60)) beats.length=0;
          if (!beats.length || beats.at(-1).value !== value) beats.push({at,value});
        }
        reg.set(r,{at,value});
      }
    }
  }
  const get = r => reg.get(r)?.value;
  const age = r => now-reg.get(r)?.at;
  const beat = beats.at(-1);
  if (!seen) return {issue:future?'clock':'empty'};
  if ((reg.has(2554) && get(2554)!==32) || (reg.has(2329) && get(2329)!==27110))
    return {issue:'version'};
  if (interrupted && beats.length<3) return {issue:'interrupted'};
  if (!reg.size) return {issue:'pairs'};
  if (!beat) return {issue:'missing'};
  if (now-beat.at>=WINDOW) return {issue:'stale'};
  if (beats.length<3) return {issue:'warming',steps:beats.length-1};
  if (!reg.has(2554) || !reg.has(2329)) return {issue:'map'};
  const baseAge = Math.max(now-beat.at, age(2554), age(2329));
  if (baseAge >= WINDOW) return {issue:'map'};
  // Each field carries its own age. Invalid values never become zeros.
  function read(r, valid, ...others) {
    const elapsed = Math.max(...[r,...others].map(age));
    return valid && elapsed < WINDOW ? [get(r),elapsed] : null;
  }
  const date = new Date(beat.at);
  return {frame:{v:1, source:'stand', counter:beat.value, age:baseAge,
    time:date.toTimeString().slice(0,8),
    pressure:read(2302,get(2303)===1 && get(2308)>=1 && get(2308)<=4 && get(2302)<=1600,2303,2308),
    target:read(2360,get(2360)>=10 && get(2360)<=1190 && get(2360)%10===0),
    mode:read(2300,true), run:read(2306,get(2306)<=15),
    hz:[0,1,2,3].map(k=>{
      const raw=get(2500+k), state=get(2510+k);
      return read(2500+k,get(2509)===27401 && ((state===1 && raw===0) ||
        (state===2 && raw>0 && raw<=5990)),2509,2510+k);
    })}};
}

function decode(buffer, now) {
  return inspect(buffer, now).frame ?? null;
}

const reasons = {
  file:'Не удалось прочитать журнал',
  empty:'В журнале нет строк Стенда за последние 50 с',
  clock:'В журнале отметки из будущего. Проверьте часы ПК',
  version:'Несовместимая версия карты или схемы ПЛК',
  interrupted:'После ошибки опроса или сбоя времени ждём новую серию',
  pairs:'Есть строки Стенда без подтверждённых пар FC03',
  missing:'В ответах пока нет счётчика ПЛК',
  stale:'Нет свежего изменения счётчика за 15 с',
  map:'Нет свежего подтверждения карты и схемы за 15 с'
};

// Re-read independently each time, including after log rotation. No network or retained samples.
async function ready(file, report=console.log) {
  const until=performance.now()+60000;
  let previous;
  while (performance.now()<until) {
    let result;
    try {result=inspect(tail(file), Date.now());} catch {result={issue:'file'};}
    if (result.frame) return result.frame;
    const message=result.issue==='warming'
      ? 'Ждём два изменения счётчика. Подтверждено '+result.steps+' из 2'
      : reasons[result.issue];
    if (message!==previous) report(message);
    previous=message;
    if (result.issue==='version' || result.issue==='file') break;
    await sleep(Math.min(2000, Math.max(0,until-performance.now())));
  }
  return null;
}

if (require.main===module) {
  if (process.argv.length!==4 || process.argv[2]!=='--check') {
    console.error('Для проверки укажите --check и файл журнала.');
    process.exitCode=2;
  } else {
    ready(process.argv[3]).then(frame=>{
      if (!frame) {
        console.log('Свежая проба Стенда не подтверждена.');
        process.exitCode=1;
      } else {
        console.log('Стенд готов к просмотру.',frame.time,'Счётчик ПЛК',frame.counter);
      }
    });
  }
}
module.exports = {decode,tail,inspect,ready};
