// Exercise the actual POST contract with a synthetic reader and a local fake service.
'use strict';
const assert=require('node:assert/strict');
const {test}=require('node:test');
const source=require('./stand.cjs');
const crypto=require('node:crypto');
const post={counter:140,time:'01:02:03',age:500,pressure:null,target:[450,1400],hz:[null,null,null,null]};
let elapsed=0, wait=0, available=true;
global.performance={now:()=>elapsed};
require('node:timers/promises').setTimeout=async ms=>{elapsed+=ms};
source.tail=()=>Buffer.alloc(0);
source.ready=async()=>{elapsed+=wait;return available?post:null};
source.decode=()=>({...post,counter:post.counter+Math.floor(elapsed/6000),extra:'must never leave this process'});
const {session,send,start}=require('./publish.cjs');

test('Fixed destination, no caching, no plaintext, no extra tags, no redirects or rate-limit retries',async()=>{
  let attempts=0,body;
  const link=session(crypto.randomBytes(16));
  const seal=link.seal;
  link.seal=data=>{body=data;return seal(data)};
  const calls=[];
  const transport=async (url,opts)=>{
    calls.push({url,opts});
    if(++attempts===1)return new Response(null,{headers:{date:new Date().toUTCString()}});
    return new Response(null,{status:429});
  };
  await assert.rejects(send('fixture',link,transport,()=>{}),/Stopped/);
  assert.equal(calls.length,2);
  assert.equal(calls[0].url,'https://ntfy.sh/v1/health');
  const {url,opts}=calls[1];
  assert.deepEqual(body.frame,{v:1,source:'stand',...post});
  assert.equal(url,'https://ntfy.sh/'+link.topic);
  assert.equal(opts.headers['X-Cache'],'no');
  assert.equal(opts.headers['X-Firebase'],'no');
  assert.equal(opts.method,'POST');
  assert.equal(opts.redirect,'error');
  assert.match(opts.body,/^[A-Za-z0-9+/]{720}$/);
});

test('No upload without a service clock',async()=>{
  let calls=0;
  await assert.rejects(send('fixture',session(crypto.randomBytes(16)),async()=>{
    calls++;return new Response(null);
  }),/clock/);
  assert.equal(calls,1);
});

test('No connection or code when the local source is unavailable',async()=>{
  available=false;
  let calls=0;
  const lines=[];
  try {
    await assert.rejects(start('fixture',async()=>{calls++},line=>lines.push(line),()=>{}),/Source unavailable/);
    assert.equal(calls,0);
    assert.equal(lines.some(s=>/^[A-F0-9]{4} /.test(s)),false);
  } finally {
    available=true;
  }
});

test('A rejected first POST never displays a code',async()=>{
  const lines=[];
  const transport=async(_,opts)=>opts.method==='POST'?new Response(null,{status:429}):
    new Response(null,{headers:{date:new Date().toUTCString()}});
  await assert.rejects(start('fixture',transport,line=>lines.push(line),()=>{}),/Stopped/);
  assert.equal(lines.some(s=>/^[A-F0-9]{4} /.test(s)),false);
});

test('Startup wait counts towards deadline. Exactly one code follows service acceptance',async()=>{
  elapsed=0;
  wait=58000;
  const posts=[],codes=[];
  const transport=async(_,opts)=>{
    if(opts.method==='POST')posts.push(elapsed);
    return new Response(null,{headers:{date:new Date().toUTCString()}});
  };
  try {
    await start('fixture',transport,text=>{
      if(/^(?:[A-F0-9]{4} ){7}[A-F0-9]{4}$/.test(text))codes.push(posts.length);
    },()=>{});
    assert.deepEqual(codes,[1]);
    assert.equal(posts[0],58000);
    assert.ok(posts.length>180 && posts.length<=200);
    assert.ok(elapsed<=1200000 && posts.at(-1)<1194000);
    assert.ok(posts.slice(1).every((time,i)=>time-posts[i]>=6000));
  } finally {
    elapsed=0;
    wait=0;
  }
});
