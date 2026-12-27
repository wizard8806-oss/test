// Offline decoder of the existing MasterOPC log. Never opens OPC or Modbus.
'use strict';
const fs = require('node:fs');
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

function decode(buffer, now) {
  // Never share an outstanding request between stations, log snapshots or errors.
  const reg = new Map(), beats = [];
  let pending = null, last = 0;
  for (const line of lines(buffer)) {
    const row = /^\[(\d\d)-(\d\d)-(\d{4}) (\d\d):(\d\d):(\d\d)\.(\d{3})\]\s+(\w+)\s*:\s*Стенд(?=[:.])(.+)$/.exec(line);
    if (!row) continue;
    const [,d,m,y,h,i,s,f,kind,body] = row;
    const at = new Date(+y, m-1, +d, +h, +i, +s, +f).getTime();
    if (!Number.isFinite(at) || at > now || at < now-50000) continue;
    if (kind === 'ERR' || at < last) {
      pending = null; beats.length = 0; reg.clear();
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
  if (beats.length < 3 || get(2554)!==32 || get(2329)!==27110) return null;
  const baseAge = Math.max(now-beat.at, age(2554), age(2329));
  if (baseAge >= WINDOW) return null;
  // Each field carries its own age. Invalid values never become zeros.
  function read(r, valid, ...others) {
    const elapsed = Math.max(...[r,...others].map(age));
    return valid && elapsed < WINDOW ? [get(r),elapsed] : null;
  }
  const date = new Date(beat.at);
  return {v:1, source:'stand', counter:beat.value, age:baseAge,
    time:date.toTimeString().slice(0,8),
    pressure:read(2302,get(2303)===1 && get(2308)>=1 && get(2308)<=4 && get(2302)<=1600,2303,2308),
    target:read(2360,get(2360)>=10 && get(2360)<=1190 && get(2360)%10===0),
    mode:read(2300,true), run:read(2306,get(2306)<=15),
    hz:[0,1,2,3].map(k=>{
      const raw=get(2500+k), state=get(2510+k);
      return read(2500+k,get(2509)===27401 && ((state===1 && raw===0) ||
        (state===2 && raw>0 && raw<=5990)),2509,2510+k);
    })};
}
module.exports = {decode,tail};
