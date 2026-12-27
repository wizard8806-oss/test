'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const {memory,TTL}=require('./data.cjs');
const {history}=require('./history.cjs');
const {fields}=require('./sender.cjs');
const fs=require('node:fs');
const path=require('node:path');
const time=Date.UTC(2026,11,27);
const day=86400000;
const sample={source:'stand',time:'23:59:59',counter:65535,age:0,
  pressure:[298,3000],target:[300,500],hz:[[0,0],[275,100],null,null]};

test('Sender permits only known bench values and never sends local details',()=>{
  assert.equal(fields({...sample,source:'other'}),null);
  assert.equal(fields({...sample,pressure:[-1,0]}),null);
  assert.equal(fields({...sample,age:TTL}),null);
  assert.deepEqual(fields({...sample,extra:1}),sample);
});

test('Freshness includes transit and individual field ages even on clock rollback',()=>{
  const live=memory();
  assert.equal(live.accept({sent:time,frame:sample},time+2000,0),true);
  assert.equal(live.read(time-5000,9999).pressure[0],298);
  assert.equal(live.read(time-5000,10000).pressure,null);
  assert.equal(live.read(time-5000,12999).hz[0][0],0);
  assert.equal(live.read(time-5000,13000),null);
  assert.equal(live.accept({sent:time,frame:sample},time+3000,17000),false);
  assert.equal(live.accept({sent:time+16000,frame:{...sample,counter:0}},time+16000,17000),true);
  assert.equal(live.accept({sent:time+17000,frame:null},time+17000,18000),true);
  assert.equal(live.read(time+17000,18001),null);
});

test('Persistence, missing readings, and short interruption inside one 8 minute bucket',t=>{
  const dir=fs.mkdtempSync(path.join(require('node:os').tmpdir(),'history-test-'));
  t.after(()=>fs.rmSync(dir,{recursive:true,force:true}));
  const file=path.join(dir,'test.sqlite');
  let db=history(file);
  assert.equal(db.write('site',time,sample),true);
  assert.equal(db.write('site',time,sample),false);
  db.write('site',time+7000,{...sample,counter:6,pressure:[255,0],target:[320,0]});
  db.write('site',time+23000,{...sample,counter:22,hz:[[0,0],[0,0],null,null]});
  db.close();
  db=history(file);
  t.after(()=>db.close());
  assert.equal(db.last('site').count_plc,22);
  const {points,events}=db.range('site','days2',time+30000);
  assert.equal(points.length,1);
  assert.equal(points[0].gap,true);
  assert.deepEqual(points[0].signals[0].slice(0,2),[255,298]);
  assert.equal(points[0].signals[2][0],0);
  assert.equal(points[0].signals[4],null);
  assert.ok(events.some(r=>r.event.includes('Перерыв')));
  assert.ok(events.some(r=>r.event.includes('3,20')));
  assert.ok(events.every(r=>!r.event.includes('ПЧ 2')));
  assert.deepEqual(db.range('other','days2',time+30000).points,[]);
  db.write('site',time+30000,null);
  assert.equal(db.last('site').pressure,null);
});

test('Retention also covers disconnected stations and preserves the boundary',t=>{
  const db=history(':memory:');
  t.after(()=>db.close());
  db.write('a',time-366*day,sample);
  db.write('a',time-366*day+7000,null);
  db.write('b',time-365*day,sample);
  db.write('c',time,sample);
  db.prune(time);
  assert.equal(db.last('a'),undefined);
  assert.equal(db.range('a','day',time-366*day+7000).events.length,0);
  assert.equal(db.last('b').count_plc,65535);
  assert.equal(db.last('c').count_plc,65535);
});
