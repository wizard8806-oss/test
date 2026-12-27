// Single replica, station-scoped viewing. The public endpoint terminates HTTPS upstream.
'use strict';
const crypto=require('node:crypto');
const fs=require('node:fs');
const path=require('node:path');
const http=require('node:http');
const scrypt=require('node:util').promisify(crypto.scrypt);
const {memory}=require('./data.cjs');
const {parse,load}=require('./config.cjs');
const {history,spans}=require('./history.cjs');
const cookie='__Host-stand';
const life=12*60*60;
const digest=s=>crypto.createHash('sha256').update(s).digest();
const read=f=>fs.readFileSync(path.join(__dirname,f),'utf8');

function page(){
  const js=read('../bench_phone/display.js')+'\n'+read('client.js')+'\n'+read('chart.js');
  const hash=crypto.createHash('sha256').update(js).digest('base64');
  return read('../bench_phone/view.html').replace('__HASH__',hash)
    .replace('__CONNECT__',"'self'").replace('__CONTROLS__',read('controls.html').replace('<button type="button" id="exit"',read('history.html')+'<button type="button" id="exit"'))
    .replace('<div id="state"', '<label id="stationBox" hidden>Станция<select id="station" aria-label="Выбор станции"></select></label><div id="state"')
    .replace('__SCRIPT__',()=>js).replace('</style>',read('extra.css')+'</style>')
    .replace('Запуск просмотра','Подключение')
    .replace('<h1>Стенд</h1>','<h1>Станции</h1>').replace('<title>Стенд','<title>Станции');
}

async function json(req){
  if(!/^application\/json(?:;\s*charset=utf-8)?$/i.test(req.headers['content-type']||''))return null;
  const parts=[];
  let n=0;
  for await(const chunk of req){
    n+=chunk.length;
    if(n>2048)return null;
    parts.push(chunk);
  }
  try{return JSON.parse(Buffer.concat(parts).toString('utf8'));}catch{return null;}
}

function handler({config=load,origin=process.env.STAND_ORIGIN,archive=history(process.env.STAND_DB)}={}){
  const base=new URL(origin);
  if(base.protocol!=='https:' || base.origin!==origin)throw Error('Set STAND_ORIGIN to the HTTPS origin without a path');
  const index=page(), samples=new Map(),sessions=new Map();
  const hash=index.match(/script-src 'sha256-([^']+)'/)[1];
  function stream(id){
    if(!samples.has(id))samples.set(id,memory());
    return samples.get(id);
  }
  let previous, auth, busy=false, failures=[];
  function reload(){
    const raw=config();
    if(!auth || raw!==previous){
      const next=parse(raw);
      sessions.clear();failures=[];
      for(const id of samples.keys()){
        if(auth?.devices.get(id)?.key!==next.devices.get(id)?.key)samples.delete(id);
      }
      auth=next;previous=raw;
    }
  }
  reload();
  return async(req,res)=>{
    res.setHeader('Cache-Control','no-store');
    res.setHeader('Content-Security-Policy',"default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'; script-src 'sha256-"+
      hash+"'; style-src 'unsafe-inline'; connect-src 'self'");
    res.setHeader('X-Content-Type-Options','nosniff');
    res.setHeader('X-Frame-Options','DENY');
    res.setHeader('Strict-Transport-Security','max-age=31536000');
    res.setHeader('Referrer-Policy','no-referrer');
    const done=(status,data=null)=>{
      res.writeHead(status,{'Content-Type':'application/json; charset=utf-8'});
      res.end(data===null?'':JSON.stringify(data));
    };
    const set=(v,seconds)=>res.setHeader('Set-Cookie',cookie+'='+v+'; Path=/; Max-Age='+seconds+'; HttpOnly; Secure; SameSite=Strict');
    try{
      if(!req.socket.encrypted && req.headers['x-forwarded-proto']!=='https')return done(403);
      if(req.headers.host!==base.host)return done(403);
      const route=req.method+' '+req.url;
      if(/^GET \/(?:\?group=[a-z][a-z0-9_-]{0,31})?$/.test(route)){
        res.writeHead(200,{'Content-Type':'text/html; charset=utf-8'});return res.end(index);
      }
      if(route==='HEAD /clock')return done(204);
      reload();
      if(route==='POST /feed'){
        const match=/^Bearer ([A-Za-z0-9_-]{43})$/.exec(req.headers.authorization||'');
        if(!match)return done(401);
        const hashed=digest(match[1]).toString('hex');
        const body=await json(req);
        reload();
        const station=[...auth.devices].find(([,d])=>d.key===hashed)?.[0];
        if(!station)return done(401);
        const device=stream(station);
        const prev=archive.last(station);
        if(!body || (prev && body.sent<=prev.at) || !device.accept(body))return done(400);
        try{
          if(!archive.write(station,body.sent,device.read()))throw Error('Invalid order');
        }catch{
          samples.delete(station);
          return done(503);
        }
        return done(204);
      }
      if((req.method==='POST' && req.headers.origin!==origin) ||
         (req.headers['sec-fetch-site'] && req.headers['sec-fetch-site']!=='same-origin'))return done(403);
      const now=Date.now();
      for(const [sid,info] of sessions)if(info.expires<=now)sessions.delete(sid);
      const part=new RegExp('(?:^|; *)'+cookie+'=([A-Za-z0-9_-]{43})(?:;|$)').exec(req.headers.cookie||'');
      const old=part && digest(part[1]).toString('hex');
      if(route==='POST /logout'){
        sessions.delete(old);set('',0);return done(204);
      }
      if(req.method==='GET'){
        const session=sessions.get(old);
        const group=req.headers['x-viewer-group'];
        if(!session || (group!==undefined && group!==session.group))return done(401);
        const allowed=session.scope;
        if(route==='GET /stations'){
          return done(200,allowed.map(id=>({id,title:auth.devices.get(id).title})));
        }
        const api=/^\/(current|archive|samples)\/([a-z][a-z0-9_-]{0,31})(?:\/([a-z0-9]+))?$/.exec(req.url);
        if(!api || !allowed.includes(api[2]))return done(404);
        const [,action,id,span]=api;
        if(action==='current' && !span)return done(200,{frame:stream(id).read()});
        if(action==='samples' && /^\d{13}$/.test(span)){
          const detail=archive.detail(id,Number(span));
          return detail?done(200,detail):done(404);
        }
        if(action==='archive' && Object.hasOwn(spans,span))return done(200,archive.range(id,span));
        return done(404);
      }
      if(route!=='POST /login')return done(404);
      const body=await json(req);
      if(!body || Object.keys(body).sort().join()!=='group,password' || typeof body.group!=='string' || typeof body.password!=='string' ||
         !body.password.length || Buffer.byteLength(body.password)>256)return done(400);
      // Bound both scrypt memory and attempts for this shared station, even behind a proxy.
      failures=failures.filter(t=>t>Date.now()-60000);
      if(busy || failures.length>=6 || sessions.size>=128){
        res.setHeader('Retry-After',busy?'2':'60');return done(429);
      }
      reload();
      const expected=auth;
      const user=auth.users.get(body.group);
      const check=user||auth.users.values().next().value;
      busy=true;
      try{
        const actual=await scrypt(body.password,check.salt,32,{N:131072,r:8,p:1,maxmem:192*1024**2});
        reload();
        if(auth!==expected || !crypto.timingSafeEqual(actual,check.viewer) || !user){
          failures.push(Date.now());return done(401);
        }
      }finally{busy=false;}
      const token=crypto.randomBytes(32).toString('base64url');
      sessions.delete(old);sessions.set(digest(token).toString('hex'),{expires:Date.now()+life*1000,group:body.group,scope:user.stations});
      set(token,life);return done(204);
    }catch{
      if(!res.headersSent)done(503);
      else res.end();
    }
  };
}

if(require.main===module){
  const archive=history(process.env.STAND_DB);
  archive.prune();
  setInterval(()=>archive.prune(),3600000).unref();
  const app=handler({archive});
  http.createServer({requestTimeout:10000,headersTimeout:7000,maxHeaderSize:8192},app)
    .listen(Number(process.env.PORT||8080),'127.0.0.1');
}
module.exports={handler};
