'use strict';
const {DatabaseSync}=require('node:sqlite');
const {TTL}=require('./data.cjs');
const DAY=86400000;
const spans={hour:3600000,day:DAY,days2:2*DAY};
const names=['pressure','target','hz1','hz2','hz3','hz4'];
function history(file,{days=365}={}){
  if(!file || !Number.isInteger(days)||days<1||days>3650)throw Error('Set persistent archive path and valid retention');
  const db=new DatabaseSync(file);
  db.exec(`PRAGMA journal_mode=WAL;
    PRAGMA synchronous=FULL;
    PRAGMA busy_timeout=2500;
    CREATE TABLE IF NOT EXISTS readings (
      station TEXT NOT NULL, at INTEGER NOT NULL, pc TEXT, count_plc INTEGER,
      pressure INTEGER, target INTEGER, hz1 INTEGER, hz2 INTEGER, hz3 INTEGER, hz4 INTEGER,
      PRIMARY KEY(station,at)
    ) WITHOUT ROWID;
    CREATE TABLE IF NOT EXISTS events(
      station TEXT NOT NULL, at INTEGER NOT NULL, event TEXT NOT NULL,
      PRIMARY KEY(station,at,event)
    ) WITHOUT ROWID;`);
  const insert=db.prepare('INSERT INTO readings VALUES(?,?,?,?,?,?,?,?,?,?)');
  const addEvent=db.prepare('INSERT INTO events VALUES(?,?,?)');
  const last=db.prepare('SELECT * FROM readings WHERE station=? ORDER BY at DESC LIMIT 1');
  const events=db.prepare('SELECT at,event FROM events WHERE station=? AND at>=? AND at<=? ORDER BY at DESC LIMIT 100');
  const samples=db.prepare('SELECT * FROM readings WHERE station=? AND at>=? AND at<=? ORDER BY at DESC LIMIT 641');
  function detail(id,until,now=Date.now()){
    if(!Number.isSafeInteger(until) || until>now || until<=now-2*DAY)return null;
    const from=Math.max(until-480000+1,now-2*DAY+1);
    const rows=samples.all(id,from,until);
    return {from,until,truncated:rows.length>640,rows:rows.slice(0,640).map(r=>({
      at:r.at,pc:r.pc,counter:r.count_plc,values:names.map(k=>r[k])
    }))};
  }
  const erase=['readings','events'].map(t=>db.prepare('DELETE FROM '+t+' WHERE station=? AND at<?'));
  // Seek to the next primary key prefix instead of scanning every archived sample.
  const next=db.prepare('SELECT station FROM readings WHERE station>? ORDER BY station LIMIT 1');
  function prune(now=Date.now()){
    let id='';
    while((id=next.get(id)?.station)){
      for(const q of erase)q.run(id,now-days*DAY);
    }
  }
  const gapLabel='Перерыв в показаниях';
  const gaps=db.prepare('SELECT at FROM events WHERE station=? AND at>=? AND at<=? AND event=?');
  const plot=db.prepare(`SELECT CAST((at-?)/? AS INTEGER) AS bucket,min(at) AS start,max(at) AS end,
     count(*) AS n,count(count_plc) AS good,
     ${names.map(k=>'min('+k+') AS lo_'+k+',max('+k+') AS hi_'+k+',avg('+k+') AS avg_'+k+',count('+k+') AS n_'+k).join(',')}
     FROM readings WHERE station=? AND at>=? AND at<=? GROUP BY bucket ORDER BY bucket`);
  function write(id,at,x){
    const prev=last.get(id);
    if(prev && at<=prev.at)return false;
    const values=x?[x.pressure,x.target,...x.hz].map(v=>v?.[0]??null):Array(6).fill(null);
    const continuous=prev && prev.count_plc!==null && at-prev.at<TTL;
    const changes=[];
    if(prev && prev.count_plc!==null && (!x||!continuous))changes.push(gapLabel);
    if(x){
      if(prev && !continuous)changes.push('Поступили новые данные');
      if(continuous && prev.target!==null && values[1]!==null && prev.target!==values[1])
        changes.push('Уставка '+(values[1]/100).toFixed(2).replace('.',',')+' бар');
      for(let i=0;i<4 && continuous;i++){
        const before=prev['hz'+(i+1)],hz=values[i+2];
        if(before!==null && hz!==null && (before===0)!==(hz===0))
          changes.push('ПЧ '+(i+1)+(hz===0?' · частота стала нулевой':' · появилась частота'));
      }
    }
    db.exec('BEGIN IMMEDIATE');
    try{
      insert.run(id,at,x?.time??null,x?.counter??null,...values);
      for(const event of changes)addEvent.run(id,at,event);
      db.exec('COMMIT');
    }catch(e){db.exec('ROLLBACK');throw e;}
    return true;
  }
  function range(id,span,until=Date.now()){
    if(!Object.hasOwn(spans,span))throw Error('Unknown range');
    const duration=spans[span], from=until-duration+1, step=Math.ceil(duration/360);
    const rows=plot.all(from,step,id,from,until);
    const interruptions=new Set(gaps.all(id,from,until,gapLabel).map(r=>Math.floor((r.at-from)/step)));
    return {from,until,step,days,events:events.all(id,from,until),points:rows.map(r=>({
      start:r.start,end:r.end,count:r.n,good:r.good,gap:interruptions.has(r.bucket),signals:names.map(k=>
        r['n_'+k]?[r['lo_'+k],r['hi_'+k],Math.round(r['avg_'+k]*10)/10,r['n_'+k]]:null)
    }))};
  }
  return {write,range,detail,prune,last:id=>last.get(id),close:()=>db.close()};
}
module.exports={history,spans};
