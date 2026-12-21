// Lab timestamps are MSK. Every new visibility period needs two advancing samples.
function timestamp(s) {
  if (!/^\d{14}$/.test(s)) return NaN;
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
    if(!(timestamp(run)<=t && t<=now && now-t<15000) || !/^[1-9]\d{0,9}$/.test(id)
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
if(typeof module!=='undefined')module.exports={Guard,timestamp,cursor};
