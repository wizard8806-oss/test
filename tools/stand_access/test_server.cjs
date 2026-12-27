// Test-only origin, a loopback HTTPS listener with disposable settings.
'use strict';
const fs=require('node:fs');
const path=require('node:path');
const https=require('node:https');
const {history}=require('./history.cjs');
const {handler}=require('./server.cjs');
const dir=process.argv[2];
const read=name=>fs.readFileSync(path.join(dir,name));
const archive=history(path.join(dir,'history.sqlite'));
const seed=Date.now()-2*86400000;
for(let i=0;i<24675;i++){
  const at=seed+7000*i;
  if(i>11200 && i<12400)continue;
  const f=Math.sin(i/1600)+Math.cos(i/830)*.3;
  const hz=(i%2200<1700)?Math.round(320+25*f):0;
  const frame={source:'stand',time:new Date(at).toISOString().slice(11,19),age:1000,counter:i,
    pressure:[Math.round(274+f*23+Math.sin(i/80)*6),1200],target:[i<15000?300:320,1100],
    hz:[[0,300],[hz,300],[0,300],null]};
  archive.write('s1',at,frame);
}
const server=https.createServer({key:read('tls.key'),cert:read('tls.pem')});
server.listen(0,'127.0.0.1',()=>{
  const origin='https://127.0.0.1:'+server.address().port;
  server.on('request',handler({archive,config:()=>read('access.json').toString(),origin}));
  console.log(origin);
});
