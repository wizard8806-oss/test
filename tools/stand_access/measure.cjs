// Synthetic seven-day file for capacity planning. This is not a load test.
'use strict';
const {DatabaseSync}=require('node:sqlite');
const {history}=require('./history.cjs');
const path=require('node:path');
const fs=require('node:fs');
const dir=fs.mkdtempSync(path.join(require('node:os').tmpdir(),'archive-size-'));
function measure(file){
  history(file).close();
  const db=new DatabaseSync(file);
  const add=db.prepare('INSERT INTO readings VALUES(?,?,?,?,?,?,?,?,?,?)');
  const event=db.prepare('INSERT INTO events VALUES(?,?,?)');
  const n=10,count=86400,now=Date.UTC(2026,11,27),start=now-count*7000;
  db.exec('BEGIN');
  for(let j=0;j<count;j++){
    const at=start+j*7000;
    const time=new Date(at).toISOString().slice(11,19);
    for(let k=0;k<n;k++){
      const id='station-'+String(k+1).padStart(2,'0');
      add.run(id,at,time,j%65536,200+(j+k)%90,300,0,300+j%170,0,0);
      if(j%120===0)event.run(id,at,'ПЧ 2 · появилась частота');
    }
  }
  db.exec('COMMIT');
  db.close();
  const total=fs.statSync(file).size;
  console.log({rows:n*count,events:n*count/120,total,bytesPerRow:total/n/count});
  const archive=history(file);
  for(const span of ['hour','day','days2']){
    const result=archive.range('station-02',span,now);
    console.log(span,{points:result.points.length,events:result.events.length,
      bytes:Buffer.byteLength(JSON.stringify(result))});
  }
  archive.close();
}
try{measure(path.join(dir,'sample.sqlite'));}
finally{fs.rmSync(dir,{recursive:true,force:true});}
