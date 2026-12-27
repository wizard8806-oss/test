const assert = require('node:assert/strict');
const fs = require('fs');
const path = require('path');
const base = path.resolve(__dirname,'../assets/scada/oshsky-phone-web21');
const {Guard,timestamp,cursor} = require(path.join(base,'GUARD.JS'));
const g = new Guard();
const run='20261220235958', later='20261221000001';
function sample(id,stamp,r=run){
 return [r,String(id),stamp,'OK','3,8','420','AUTO','12','1','2','3','4','OK','END'+r+'/'+id];
}
const t=timestamp('20261220235959');
assert(Number.isNaN(timestamp('20260230235958')));
assert.equal(timestamp('20261221000000')-t,1000);
assert(g.accept(sample(1,run),g.epoch,t-1000,0));
assert(!g.valid(t,1000));
assert(g.accept(sample(2,'20261220235959'),g.epoch,t,1000));
for(const s of [14,15,16,123]){
 assert(!g.accept(sample(2,'20261220235959'),g.epoch,t+1000*s,1000+1000*s));
 assert.equal(g.valid(t+1000*s,1000+s*1000),s<15);
}
assert(!g.accept(sample(3,'20261221000204'),g.epoch,t+123000,124000));
assert(g.accept(sample(1,'20261221000202',later),g.epoch,t+123000,124000));
assert(!g.valid(t+123000,124000));
assert(!g.accept(sample(300,'20261221000202'),g.epoch,t+123000,124000));
assert(g.accept(sample(2,'20261221000203',later),g.epoch,t+124000,125000));
assert(g.valid(t+124000,125000));
let previous=g.epoch;g.reset();
assert(!g.valid(t+124000,125000));
assert(!g.accept(sample(3,'20261221000204',later),previous,t+125000,126000));
function rows(p){
 const data=fs.readFileSync(path.resolve(__dirname,'../docs/reports/oshsky-phone-view-21/drive'+p+'.csv'),'utf8');
 return data.trim().split(/\r?\n/).slice(1).map(s=>s.split(',').map(x=>x===''||x==='NULL'?null:Number(x)));
}
const r=rows(4),at=n=>r.find(x=>x[3]===n);
assert.equal(at(915)[4],null);assert.equal(rows(3).find(x=>x[3]===915)[4],0);
assert.equal(at(930)[4],0);assert.equal(at(932)[6],null);assert.equal(at(932)[4],35);
for (const [n,delta] of [[1545,14000],[1784,10000]]){
 assert.equal(at(n+1)[0]-at(n)[0],delta);
 assert.equal(cursor(r,at(n)[0]+delta/2).length,0);
}
// The published excerpt has only the first row. Exercise the full collision as a fixture.
const collision=Array.from({length:11},(_,i)=>[at(1785)[0],4,at(1785)[2],1785+i]);
assert.deepEqual(cursor(collision,at(1785)[0]).map(x=>x[3]),Array.from({length:11},(_,i)=>1785+i));
console.log("PASS: 14/15/16/123, midnight, future, restart, replay, resume, null/zero, gaps, 11 equal times");

const reconnect=new Guard();
for(const [n,stamp,dt] of [[1,run,-1000],[2,'20261220235959',0],[3,'20261221000202',123000],[4,'20261221000203',124000]]){
 assert(reconnect.accept(sample(n,stamp),reconnect.epoch,t+dt,dt+1000));
 assert.equal(reconnect.valid(t+dt,dt+1000),n===2||n===4,'require second fresh frame after silence');
}
console.log('PASS same-run recovery after 123s');

const {ModemGuard}=require(path.join(base,'GUARD.JS'));
const service={station:'kut',source:'SERVICE',sampled:t,published:t,state:0,signal:30,network:'4G',mv:11675};
const m=new ModemGuard();
m.accept(service,t,0);
assert.equal(m.remaining(t+14000,14000),1000);
m.accept({...service,published:t+14000},t+14000,14000);
assert.equal(m.remaining(t+15000,15000),0,'repeat must not prolong a measurement');
assert.equal(m.remaining(t+14000,16000),0,'clock went back');
m.reset();m.accept(service,t+100,100);
assert(!m.probe,'no replay on visibility reset');
for(const patch of [{station:'bench'},{source:'MAIN'},{sampled:t+1},{published:t+1},
                    {sampled:t-15000},{published:t-20000},{state:2},{network:'4GS'},
                    {signal:33},{mv:-1},{signal:'30'},{sampled:NaN}]){
 const invalid=new ModemGuard();
 invalid.accept({...service,...patch},t,0);
 assert(!invalid.probe,JSON.stringify(patch));
}
m.accept({...service,published:t+16000,sampled:t+15900},t+16000,16000);
assert.equal(m.remaining(t+16000,16000),14900);
m.accept(null,t+16001,16001);assert(!m.probe);
console.log('PASS: independent SERVICE source, time, values, replay, explicit loss and recovery');
