// Only the bench decoder on the office PC has access to the existing log.
'use strict';
const TTL=15000;
const integer=(n,max)=>Number.isSafeInteger(n) && n>=0 && n<=max;
const field=(v,max)=>v===null || (Array.isArray(v) && v.length===2 &&
  integer(v[0],max) && integer(v[1],TTL-1));
function valid(x){
  return !!x && Object.getPrototypeOf(x)===Object.prototype &&
    Object.keys(x).sort().join(',')==='age,counter,hz,pressure,source,target,time' &&
    x.source==='stand' && integer(x.age,TTL-1) && integer(x.counter,65535) &&
    typeof x.time==='string' && /^([01]\d|2[0-3]):[0-5]\d:[0-5]\d$/.test(x.time) &&
    field(x.pressure,1600) && field(x.target,1190) &&
    (!x.target || (x.target[0]>=10 && x.target[0]%10===0)) &&
    Array.isArray(x.hz) && x.hz.length===4 && x.hz.every(h=>field(h,5990));
}
function memory(){
  let stamp=0, current=null, seenAt=0, transit=0;
  return {
    accept(body, now=Date.now(), mono=performance.now()){
      if(!body || Object.keys(body).sort().join(',')!=='frame,sent' ||
         !Number.isSafeInteger(body.sent) || body.sent<=stamp ||
         body.sent>now+1000 || now-body.sent>=TTL)return false;
      const x=body.frame, delay=Math.max(0,now-body.sent);
      if (x!==null && (!valid(x) || x.age+delay>=TTL ||
          (current && x.counter===current.counter && now-stamp<TTL))) return false;
      current=x;stamp=body.sent;seenAt=mono;transit=delay;
      return true;
    },
    read(now=Date.now(),mono=performance.now()){
      const delay=Math.max(now-stamp,Math.ceil(mono-seenAt)+transit);
      if(!current || current.age+delay>=TTL){current=null;return null;}
      const fresh=v=>v && v[1]+delay<TTL?[v[0],v[1]+delay]:null;
      const x=current;
      return {time:x.time,counter:x.counter,age:x.age+delay,
        pressure:fresh(x.pressure),target:fresh(x.target),hz:x.hz.map(fresh)};
    }
  };
}
module.exports={TTL,valid,memory};
