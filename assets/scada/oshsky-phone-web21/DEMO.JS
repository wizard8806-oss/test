// Synthetic phone walkthrough only. No operator interface or transport.
{
 const stamp=ms=>date(ms).slice(0,19).replace(/\D/g,'');
 const second=()=>Math.floor(Date.now()/1000)*1000;
 const start=second()-1800000,run=stamp(start);
 const choice=$('scenario'), initial=[], incidents=[];
 let recorded=start-1000,previous='OK';
 const cases={plc:[0,'PLC_STALE',0],radio:[0,'SERVICE',0],PRESS:[0,'PRESSURE',0],
              FAULT4:[4,'FAULT',9],LINK4:[4,'NO_REPLY',0]};
 function reading(ms){
  const t=(ms-start)/1000;
  // A recorded zero and a missing value must look different. This synthetic
  // stop and ramp deliberately do not coincide with either telemetry gap.
  const normal=2.92+.055*Math.sin(t/15)+.018*Math.sin(t/5)+.005*Math.cos(t/1.4);
  const fraction=Math.min(1,Math.max(0,(1585-t)/9,(t-1700)/12));
  const slack=Math.min(1,Math.max(0,Math.min((t-1585)/115,(1740-t)/40)));
  const pressure=normal-.36*slack;
  const hz=fraction*(35-2.7*Math.sin(t/15)+1.3*Math.cos(t/4));
  return {seq:1+t,pressure:+pressure.toFixed(2),hz:+hz.toFixed(1),amps:+(hz*.55).toFixed(1)};
 }
 function append(ms,mode){
  const {seq,pressure,hz,amps}=reading(ms);
  if(mode==='plc'||mode==='pause')return;
  for(let i=1;i<=4;i++){
   const unavailable=i===4&&mode==='LINK4';
   initial.push([ms,Number(run),seq,i,unavailable?null:i===2?hz:0,unavailable?null:i===2?amps:0,mode==='PRESS'?null:pressure,3]);
  }
 }
 for(const [sec,drive,type,code,duration] of [[1350,2,'NO_REPLY',0,9],[955,0,'PLC_STALE',0,23],[360,4,'FAULT',9,17]]){
  const at=start+sec*1000;
  incidents.push([sec,drive,type,code,at,at+duration*1000,null]);
 }
 for(let i=0;i<1800;i++){
  const ms=start+i*1000;
  if(i>=955&&i<978)continue;
  append(ms,'OK');
  if(i>=1350&&i<1359){
   const row=initial.at(-3);row[4]=null;row[5]=null;
  }
 }
 recorded=start+1799000;
 function update(){
  if(!active)return;
  const ms=second(),mode=choice.value;
  if(ms<=recorded)return;
  recorded=ms;
  if(mode==='pause')return;
  const {pressure,seq,hz,amps}=reading(ms);
  const changed=mode!==previous;
  if(changed){
   if(cases[previous])incidents[0][5]=ms;
   if(cases[mode])incidents.unshift([seq,...cases[mode],ms,null,null]);
   previous=mode;
  }
  const dec=n=>n.toFixed(1).replace('.',',');
  const flag=['FAULT4','LINK4','PRESS'].includes(mode)?mode:'OK';
  const status=hz>0?'Работа\n'+dec(hz)+' Гц · '+dec(amps)+' А':'Остановлен';
  const plc=mode==='plc'?null:[run,String(seq),stamp(ms),'OK',pressure.toFixed(2),'300','AUTO','99',
    'Остановлен',status,'Остановлен','Остановлен',flag,'END'+run+'/'+seq];
  const service=mode==='radio'?null:{station:'kut',source:'SERVICE',sampled:ms,published:ms,state:0,signal:30,network:'4G',mv:11675};
  append(ms,mode);
  while(initial.length&&initial[0][0]<ms-2400000)initial.splice(0,4);
  receiveNow({plc,service},gate.epoch);
  if(changed||!revision||ms-revision>=5000)receiveArchive({at:ms,rows:initial.slice(),events:incidents});
 }
 choice.onchange=()=>{
  if(choice.value==='plc')gate.reset();
  if(choice.value==='radio')modem.reset();
  openPage(0);
 };
 window.addEventListener('pageshow',update);
 setInterval(update,250);
}
