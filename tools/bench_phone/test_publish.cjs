// Exercise the actual POST contract with a synthetic reader and a local fake service.
'use strict';
const assert=require('node:assert/strict');
const {test}=require('node:test');
const source=require('./stand.cjs');
const crypto=require('node:crypto');
const post={counter:140,time:'01:02:03',age:500,pressure:null,target:[450,1400],hz:[null,null,null,null]};
source.tail=()=>Buffer.alloc(0);
source.decode=()=>({...post,extra:'must never leave this process'});
const {session,send}=require('./publish.cjs');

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
