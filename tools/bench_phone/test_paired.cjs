'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const crypto=require('node:crypto');
const fs=require('node:fs');
const path=require('node:path');
const os=require('node:os');
const {spawnSync}=require('node:child_process');
const {bind,binding,pairedSession,start}=require('./paired.cjs');
const source=require('./stand.cjs');
let elapsed=0;
global.performance={now:()=>elapsed};
require('node:timers/promises').setTimeout=async ms=>{elapsed+=ms};
// The sender captures the decoder functions on module load.
let mockRead;
source.tail=()=>Buffer.alloc(0);
source.decode=()=>mockRead();
const {session}=require('./publish.cjs');
function location(t) {
  const folder=fs.mkdtempSync(path.join(os.tmpdir(),'viewer-'));
  t.after(()=>fs.rmSync(folder,{recursive:true,force:true}));
  return path.join(folder,'viewer.key');
}
function setup(t) {
  const file=location(t);
  const pair=crypto.generateKeyPairSync('x25519');
  const x=bind(pair.publicKey.export({format:'jwk'}).x,file);
  const publicKey=crypto.createPublicKey({format:'jwk',key:{kty:'OKP',crv:'X25519',x}});
  const shared=crypto.diffieHellman({privateKey:pair.privateKey,publicKey});
  const root=Buffer.from(crypto.hkdfSync('sha256',shared,Buffer.alloc(0),'stand-phone/binding/v2',32));
  assert.deepEqual(binding(file),root);
  return {file,root,x};
}
test('Offline provisioning only returns a public key, never overwrites an existing file',t=>{
  const {file,root,x}=setup(t);
  assert.equal(x.length,43);
  assert.throws(()=>bind(x,file));
  assert.deepEqual(binding(file),root);
  assert.throws(()=>bind('invalid',location(t)));
  const bad=location(t);
  fs.writeFileSync(bad,Buffer.alloc(32));
  assert.throws(()=>binding(bad));
  fs.writeFileSync(bad,Buffer.alloc(5));
  assert.throws(()=>binding(bad));
  assert.throws(()=>binding(location(t)));
});
test('A second personal file or a different selection has a different topic',t=>{
  const a=setup(t),b=setup(t);
  const pin='00001234';
  const topic=pairedSession(a.root,pin).topic;
  const derived=crypto.hkdfSync('sha256',a.root,Buffer.from(pin),'stand-phone/pin/v2',32);
  assert.equal(topic,session(Buffer.from(derived)).topic);
  assert.notEqual(topic,pairedSession(b.root,pin).topic);
  assert.notEqual(topic,pairedSession(a.root,'00001235').topic);
  assert.throws(()=>pairedSession(a.root,'1234567A'));
  assert.throws(()=>pairedSession(a.root,'123456789'));
});
test('No transfer from the command line without a visible console',()=>{
  const run=spawnSync(process.execPath,['paired.cjs','--live-20min','unused'],{cwd:__dirname});
  assert.equal(run.status,1);
  assert.equal(run.stdout.length,0);
});
test('No code or POST before source readiness and acceptance, eight digits once, same limits',async t=>{
  const {file,root}=setup(t);
  const view={counter:104,time:'10:00:00',age:1000,pressure:null,target:[420,1000],hz:[null,null,null,null]};
  const read=()=>({...view,counter:Math.floor(elapsed/1000)+view.counter});
  let enabled=false, accept=false, calls=0;
  const times=[],codes=[];
  mockRead=read;
  t.mock.method(source,'ready',async()=>{elapsed+=2000;return enabled?read():null});
  const transport=async (url,opts)=>{
    calls++;
    if (opts.method==='POST') {
      times.push([elapsed,url]);
      if(!accept)return new Response(null,{status:429});
      assert.equal(opts.body.length,720);
    }
    return new Response(null,{headers:{date:new Date().toUTCString()}});
  };
  const line=s=>{if(/^\d{4} \d{4}$/.test(s))codes.push([s.replace(' ',''),times.length]);};
  const attempt=()=>start('mock',file,transport,line,()=>{});
  await assert.rejects(attempt(),/Source unavailable/);
  assert.equal(calls,0);
  enabled=true;
  await assert.rejects(attempt(),/Stopped/);
  assert.equal(codes.length,0);
  times.length=0;
  accept=true;
  elapsed=0;
  await attempt();
  assert.equal(codes.length,1);
  assert.equal(codes[0][1],1);
  const expected='https://ntfy.sh/'+pairedSession(root,codes[0][0]).topic;
  assert.ok(times.every(([ms,url],i)=>url===expected && (!i||ms-times[i-1][0]>=6000)));
  assert.ok(times.length>180 && times.length<=200 && elapsed<=1200000);
  assert.deepEqual(binding(file),root);
});
