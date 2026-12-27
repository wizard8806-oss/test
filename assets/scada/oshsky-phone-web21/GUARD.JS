// Lab timestamps are MSK. Every new visibility period needs two advancing samples.
function timestamp(s) {
  if (typeof s!=='string' || !/^\d{14}$/.test(s)) return NaN;
  const a = s.match(/^(....)(..)(..)(..)(..)(..)$/).slice(1).map(Number);
  const t = Date.UTC(a[0],a[1]-1,a[2],a[3]-3,a[4],a[5]);
  return new Date(t+10800000).toISOString().replace(/\D/g,'').slice(0,14)===s ? t : NaN;
}
class Guard {
  constructor(){ this.epoch=0; this.reset(); }
  reset(){ this.epoch++; this.ready=false; this.lastTick=null; }
  accept(frame,epoch,now,mono){
    if(epoch!==this.epoch || !Array.isArray(frame) || frame.length!==14) return false;
    const [run,id,stamp]=frame, n=Number(id), t=timestamp(stamp);
    if(frame[3]==='BAD' || !(timestamp(run)<=t && t<=now && now-t<15000) || !/^[1-9]\d{0,9}$/.test(id)
       || frame[13]!=='END'+run+'/'+id || !['OK','FAULT4','PRESS','RADIO','LINK4'].includes(frame[12]))return false;
    const old=this.frame;
    if(old && (run<old[0] || t<this.time || (run===old[0] && n<=Number(old[1]))))return false;
    this.ready=!!old && old[0]===run && this.lastTick!==null &&
      mono>=this.lastTick && mono-this.lastTick<15000 && now-this.time<15000 && t>this.time;
    this.lastTick=mono; this.frame=frame; this.time=t;
    return true;
  }
  valid(now,mono){
    return this.ready && now>=this.time && now-this.time<15000 &&
      mono>=this.lastTick && mono-this.lastTick<15000;
  }
}
function cursor(rows,ms){
  return rows.filter(r=>r[0]===ms);
}
// SERVICE is an independent reading. A republished measurement cannot extend its life.
class ModemGuard {
  constructor(){this.watermark=0;this.published=0;this.reset()}
  reset(){this.probe=null}
  accept(probe,now,mono){
    if(!probe || probe.station!=='kut' || probe.source!=='SERVICE')return this.reset();
    const {sampled,published,signal,network,mv,state}=probe;
    if(!Number.isSafeInteger(published)||published>now||published<this.published||now-published>=20000)
      return this.reset();
    if(state!==0 || !Number.isSafeInteger(sampled) || sampled<=0 || sampled>published ||
       now-sampled>=15000 || sampled<this.watermark ||
       !Number.isInteger(signal) || !(signal>=0 && signal<=32 || signal===99) ||
       !['2G','3G','4G',null].includes(network) || !Number.isInteger(mv) || mv<0 || mv>4294967295)
      return this.reset();
    this.published=published;
    if(sampled===this.watermark)return;
    this.watermark=sampled;
    this.probe={sampled,published,signal,network,mv};
    this.tick=mono;
    this.ttl=15000-(now-sampled);
  }
  remaining(now,mono){
    if(!this.probe||now<this.watermark||mono<this.tick)return 0;
    return Math.max(0,Math.min(this.ttl-(mono-this.tick),15000-(now-this.watermark)));
  }
}
if(typeof module!=='undefined')module.exports={Guard,ModemGuard,timestamp,cursor};
