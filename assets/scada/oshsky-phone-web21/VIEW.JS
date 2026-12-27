'use strict';
const $=id=>document.getElementById(id), tabs=[...document.querySelectorAll('nav button')];
const gate=new Guard(), live=$('live'), warning=$('warning');
let driveFilter=0;
let painted="",page=0, feed=[], rows=[], selection, pos, center, selectedKey, active=true, lastCheck=performance.now();
const date=ms=>new Date(Number(ms)+10800000).toISOString().slice(0,23).replace('T',' ');
function box(parent,text,cls='',tag='div'){
 const el=document.createElement(tag);el.textContent=text;el.className=cls;parent.append(el);return el;
}
function openPage(n){
 if(n!==page)window.scrollTo(0,0);
 page=n; tabs.forEach((el,i)=>el.setAttribute('aria-current',String(i===n)));
 $('events').hidden=n!==2;$('history').hidden=n!==3;
 if(n===2)list();if(n===3)graph();show();
}
tabs.forEach((el,i)=>el.onclick=()=>{if(i===2){driveFilter=0;archivePage=0}openPage(i)});
const modem=new ModemGuard();
let independent=false;
function clearSamples(){
 gate.reset();
 modem.reset();
 painted='';
}
function expireAt(el,ttl){
 el.style.animation='none';el.style.visibility='';void el.offsetWidth;
 el.style.setProperty('--ttl',Math.ceil(ttl)+'ms');el.style.animation='';
}
function line(parent,label,value){
 const row=box(parent,'','line');
 box(row,label,'','span');box(row,value,'','span');
}
function showRadio(now,mono){
 const root=$('radio'),ttl=modem.remaining(now,mono);
 root.hidden=page>1||(!independent&&page===0);
 if(root.hidden){root.replaceChildren();return}
 const probe=modem.probe;
 const age=ttl?Math.floor((now-probe.sampled)/1000):null;
 const key=[page,independent,probe?.sampled,age,gate.valid(now,mono)].join('/');
 if(key===root.dataset.key&&root.childElementCount)return;
 root.dataset.key=key;root.replaceChildren();
 const card=box(root,'',ttl?'expiring':'');
 const title=box(card,'','split');
 box(title,'Модем TELEOFIS','','b');
 box(title,ttl?'Опрос '+age+' с назад':'Нет свежей пробы','indicator '+(ttl?'good':'bad'));
 if(ttl){
  const {network,mv,signal,sampled}=probe;
  const volts=mv?(mv/1000).toFixed(3).replace('.',',')+' В':'—';
  const csq=signal===99?'—':String(signal);
  if(page===0)box(card,(network||'Сеть неизвестна')+'  ·  Сигнал '+csq+'  ·  '+volts,'caption');
  else{
   line(card,'Сеть',network||'—');line(card,'Сигнал CSQ',csq);line(card,'Питание',volts);
   line(card,'Измерение',date(sampled).slice(11,19)+' МСК');
  }
  expireAt(card,ttl);
  expireAt(box(root,'Модем · нет свежей пробы','expiry'),ttl);
 }
 if(page===1||!gate.valid(now,mono))
  box(card,independent?'M2M24 проверяет модем отдельно. Ответ ПЛК проверяется через MasterOPC.':'Отдельная метка времени модема не поступает.','caption');
}
function trend(parent){
 const end=gate.time,begin=end-120000;
 const data=rows.filter(r=>r[3]===2&&String(r[1])===gate.frame[0]&&r[0]>=begin&&r[0]<=end);
 if(!archiveFresh||data.length<2||end-data.at(-1)[0]>15000)return;
 const values=data.flatMap(r=>r.slice(6,8)).filter(Number.isFinite);
 if(!values.length)return;
 const lo=Math.floor(Math.min(...values)*10)/10-.1,hi=Math.ceil(Math.max(...values)*10)/10+.1;
 const plot=box(parent,'','lineplot','canvas');
 plot.width=720;plot.height=130;
 plot.setAttribute('aria-label','Давление и уставка за последние две минуты, бар');
 const ctx=plot.getContext('2d');
 const x=t=>720*(t-begin)/(end-begin),y=v=>124-118*(v-lo)/(hi-lo);
 for(const ch of [7,6]){
  ctx.strokeStyle=ch===7?'#5be2bf':'#68c7ff';ctx.lineWidth=ch===7?2.5:4;
  ctx.setLineDash(ch===7?[12,8]:[]);ctx.beginPath();
  let prev;
  for(const r of data){
   if(!Number.isFinite(r[ch])){prev=null;continue}
   const contiguous=prev&&prev[2]+1===r[2]&&r[0]>prev[0]&&r[0]-prev[0]<2000;
   if(contiguous)ctx.lineTo(x(r[0]),y(r[ch]));else ctx.moveTo(x(r[0]),y(r[ch]));
   prev=r;
  }
  ctx.stroke();
 }
 const ticks=box(parent,'','ticks');
 box(ticks,'−2 мин');box(ticks,'Давление','blue');box(ticks,'Уставка','good');box(ticks,date(end).slice(11,19));
}
function paintLive(f){
 const focused=Array.from(live.querySelectorAll('button')).indexOf(document.activeElement);
 live.replaceChildren();
 if(page===1){
  const plc=box(live,'','','section');
  const title=box(plc,'','split');
  box(title,'ПЛК · Кут','','b');box(title,'Есть данные','indicator good');
  line(plc,'Источник',document.documentElement.dataset.demo?'Имитатор':'Данные ПЛК');
  line(plc,'Принято',date(gate.time).slice(11,19)+' МСК');
  line(plc,'Проба','№'+f[1]);
  line(plc,'Начало серии',date(timestamp(f[0])).slice(0,19));
  return;
 }
 const card=box(live,'','metrics','section');
 const title=box(card,'','split');
 box(title,'Станция','','h2');
 box(title,({AUTO:'Автоматический',MANUAL:'Ручной'})[f[6]]||f[6],'statusText');
 const metrics=box(card,'','grid');
 const sp=typeof f[5]==='string'&&/^\d+$/.test(f[5])?Number(f[5]):NaN;
 const pressure=f[12]==='PRESS'||!/^\d+(?:[.,]\d+)?$/.test(f[4])?'—':String(f[4]).replace('.',',');
 for(const [label,v,cls] of [['Давление',pressure,'blue'],['Уставка',Number.isFinite(sp)?(sp/100).toFixed(2).replace('.',','):'—','good']]){
  const col=box(metrics,'');box(col,label,'muted');
  box(box(col,v,cls,'strong'),' бар','metric-unit','span');
 }
 if(pressure==='—')box(card,'Давление не подтверждено','bad');
 else trend(card);
 box(live,'Насосы · нажмите для просмотра событий','caption');
 const grid=box(live,'','grid pumps');
 for(let i=1;i<=4;i++){
  const fault=i===4&&f[12]==='FAULT4',lost=i===4&&f[12]==='LINK4';
  const value=lost?'Нет данных':fault?'Код 9':f[i+7];
  const cls=fault||lost?'bad':/^Работа(?:\s|$)/u.test(value)?'active':'';
  const b=box(grid,'','pump '+cls,'button');
  box(b,'ПЧ'+i,'row','span');box(b,value,'value','span');
  if(focused===i-1)b.focus({preventScroll:true});
  b.onclick=()=>{driveFilter=i;archivePage=0;openPage(2)};
 }
 if(!independent){
  const signal=f[12]==='RADIO'||/\b99\b/.test(f[7])?'нет данных':'время пробы неизвестно';
  box(live,'Модем · '+signal,'caption');
 }
}
function show(){
 const now=Date.now(),mono=performance.now();
 if(mono-lastCheck>3000||mono<lastCheck)clearSamples();
 lastCheck=mono;
 const valid=active&&gate.valid(now,mono);
 live.hidden=!valid||page>1;
 warning.hidden=false;
 const fresh=revision>0&&now>=revision&&now-revision<15000;
 if(fresh!==archiveFresh){
  archiveFresh=fresh;
  if(page===2)list();if(page===3)graph();
 }
 $('status').textContent=revision?'Архив · '+feed.length+' · '+date(revision).slice(11,19)+' МСК'+(fresh?'':' · устарел'):'Архив · ожидание';
 showRadio(now,mono);
 if(!valid){
  painted='';live.replaceChildren();$('sample').textContent='';
  warning.style.animation='none';warning.style.position='static';warning.style.visibility='visible';
  const pending=gate.lastTick!==null&&gate.time<=now&&now-gate.time<15000;
  const message=pending?'Ждём вторую пробу ПЛК':'Нет свежих данных ПЛК';
  const detail=gate.time?'Последняя проба в '+date(gate.time).slice(11,19)+' МСК.':'Ожидаем данные станции.';
  if(warning.textContent!==message+detail){
   warning.replaceChildren();box(warning,message,'','strong');box(warning,detail);
  }
  return;
 }
 const f=gate.frame,age=Math.floor((now-gate.time)/1000);
 const key=[page,f[0],f[1],age,independent,archiveFresh,revision].join('/');
 if(key===painted)return;
 painted=key;
 const ttl=Math.min(15000-(now-gate.time),15000-(mono-gate.lastTick));
 warning.style.position='';
 for(const el of [live,warning,$('sample')])expireAt(el,ttl);
 warning.textContent='Нет свежих данных ПЛК · последняя проба в '+date(gate.time).slice(11,19)+' МСК';
 $('sample').textContent='ПЛК · №'+f[1]+' · '+age+' с · '+date(gate.time).slice(11,19)+' МСК';
 if(page<=1)paintLive(f);
}
function reset(){clearSamples();active=!document.hidden;show()}
document.addEventListener('visibilitychange',reset);
window.onpagehide=()=>{active=false;clearSamples();show()};window.onpageshow=reset;
function archiveCheck(){
 return (archiveFresh?'':'Актуальность не подтверждена · ')+(revision?'проверка '+date(revision)+' МСК':'ожидание архива');
}
function kind(e){
 return e[2]==='FAULT'?'Код '+e[3]:({SERVICE:'Связь с модемом',PRESSURE:'Давление',NO_REPLY:'Нет данных',PLC_STALE:'Связь с ПЛК'}[e[2]]||e[2]);
}
function resolution(e){
 return e[5]?'Восстановление '+date(e[5])+' · '+((e[5]-e[4])/1000).toFixed(1)+' с':archiveFresh?'Активно':'Нет отметки завершения';
}
function ack(e){return e[6]?'Квитировано '+date(e[6]):'Нет данных о квитировании'}
function list(){
 const target=$('events');target.replaceChildren();
 const count=25,items=driveFilter?feed.filter(e=>e[1]===driveFilter):feed;
 if(driveFilter){
  const all=box(target,'ПЧ'+driveFilter+' · Показать все события','','button');
  all.onclick=()=>{driveFilter=0;archivePage=0;list()};
 }
 if(!items.length)box(target,revision?'В выборке нет событий':'Ожидание архива');
 archivePage=Math.min(archivePage,Math.max(0,Math.ceil(items.length/count)-1));
 if(items.length>count){
  const nav=box(target,'','grid');
  for(const [label,delta] of [['Новее',-1],['Старее',1]]){
   const go=box(nav,label,'','button');
   go.disabled=archivePage+delta<0||(archivePage+delta)*count>=items.length;
   go.onclick=()=>{archivePage+=delta;list()};
  }
 }
 box(target,archiveCheck(),'caption');
 for(const e of items.slice(count*archivePage,count*(archivePage+1))){
  const b=box(target,'','card','button');
  box(b,(e[1]?'ПЧ'+e[1]:'Станция')+' · '+kind(e),'','strong');
  box(b,date(e[4])+' · ID '+e[0]);box(b,resolution(e));box(b,ack(e),'','small');
  b.onclick=()=>{selection=e[0];if(e[1]>=1&&e[1]<=4)$('drive').selectedIndex=e[1]-1;center=pos=Math.floor(e[4]/1000)*1000;selectedKey=null;openPage(3)};
 }
}
$('backEvents').onclick=()=>openPage(2);
$('atEvent').onclick=()=>{
 const ev=feed.find(e=>e[0]===selection);
 if(!ev)return;
 if(ev[1]>=1&&ev[1]<=4)$('drive').selectedIndex=ev[1]-1;
 center=Math.floor(ev[4]/1000)*1000;move(center);
};
function graph(){
 const ev=selection==null?feed[0]:feed.find(e=>e[0]===selection);
 $('atEvent').disabled=!ev;
 if(!ev){$('point').disabled=true;$('episode').textContent=selection==null?'Ожидание архива':'Событие отсутствует в выборке';$('plot').getContext('2d').clearRect(0,0,700,260);for(const id of ['axis','info','values','number','minute'])$(id).replaceChildren();return}
 if(selection==null&&ev[1]>=1&&ev[1]<=4)$('drive').selectedIndex=ev[1]-1;
 selection=ev[0];if(pos==null)pos=center=Math.floor(ev[4]/1000)*1000;
 $('episode').textContent=(ev[1]?'ПЧ'+ev[1]:'Станция')+' · ID '+selection+' · '+date(ev[4])+' МСК · график ПЧ'+($('drive').selectedIndex+1);
 const details=$('episode');
 box(details,kind(ev)+' · '+resolution(ev));box(details,ack(ev),'','small');
 box(details,archiveCheck(),archiveFresh?'good':'bad','div');
 const span=Number($('period').value)*500,lo=center-span,hi=center+span;
 const pump=$('drive').selectedIndex+1, ch=$('channel').selectedIndex+4;
 const data=rows.filter(r=>r[3]===pump&&r[0]>=lo&&r[0]<=hi);
 const scale=$('point');scale.disabled=false;scale.min=lo/1000;scale.max=hi/1000;scale.value=pos/1000;
 const ctx=$('plot').getContext('2d'),x=t=>700*(t-lo)/(hi-lo);
 ctx.clearRect(0,0,700,260);
 let prior=null,max=data.reduce((a,r)=>Math.max(a,r[ch]||0),1);
 ctx.strokeStyle='#25405a';ctx.lineWidth=1;
 for(let j=0;j<=4;j++){
  ctx.beginPath();ctx.moveTo(0,240-j*52.5);ctx.lineTo(700,240-j*52.5);ctx.stroke();
 }
 ctx.strokeStyle='#86dcff';ctx.lineWidth=3;ctx.fillStyle='#86dcff';
 for(const r of data){
  if(r[ch]==null){prior=null;continue}
  const y=240-r[ch]*210/max;
  if(prior&&prior[1]===r[1]&&prior[2]+1===r[2]&&r[0]>prior[0]&&r[0]-prior[0]<2000){
   ctx.beginPath();ctx.moveTo(x(prior[0]),240-prior[ch]*210/max);ctx.lineTo(x(r[0]),y);ctx.stroke();
  }
  ctx.fillRect(x(r[0])-2,y-2,4,4);prior=r;
 }
 $('axis').textContent=date(lo).slice(11,19)+' — '+date(hi).slice(11,19)+' · '+$('channel').selectedOptions[0].text+' · 0–'+max+(ev[4]>=lo&&ev[4]<=hi?' · событие красным':' · событие за пределами окна');
 if(ev[4]>=lo&&ev[4]<=hi){ctx.fillStyle='#ff7272';ctx.fillRect(x(ev[4])-2,0,4,26)}
 ctx.fillStyle='#ffb458';ctx.fillRect(x(pos),28,3,232);
 const minute=Math.floor(pos/60000)*60000;
 const bucket=rows.filter(r=>r[3]===pump&&r[0]>=minute&&r[0]<minute+60000);
 const values=bucket.filter(r=>r[ch]!=null);
 const complete=values.length===60&&values.every((r,i)=>r[0]===minute+1000*i&&r[1]===values[0][1]&&r[2]===values[0][2]+i);
 $('minute').textContent=date(minute).slice(11,16)+' · '+(complete?'Полная минута':'Неполная минута')+
  ' · максимум '+(values.length?values.reduce((a,r)=>Math.max(a,r[ch]),-Infinity)+' '+['Гц','А','бар','бар'][ch-4]:'—');
 const exact=cursor(data,pos),sel=$('number');sel.replaceChildren();sel.hidden=!exact.length;
 for(const r of exact){const o=new Option('№'+r[2]+' · '+r[1],r[1]+'/'+r[2]);sel.add(o);if(o.value===selectedKey)sel.value=o.value}
 if(selectedKey && !exact.some(r=>r[1]+'/'+r[2]===selectedKey)){
  sel.selectedIndex=-1;
  $('info').textContent='Выбранная проба отсутствует · '+date(pos);
  $('values').textContent='Выберите другую пробу';return;
 }
 $('info').textContent='Курсор '+date(pos)+' · '+exact.length+' проб';
 const r=exact[sel.selectedIndex],nearest=rows.filter(r=>r[3]===pump&&r[ch]!=null).reduce((a,b)=>!a||Math.abs(b[0]-pos)<Math.abs(a[0]-pos)?b:a,null);
 const units=['Гц','А','бар','бар'];
 $('values').textContent=r?'ПЧ'+pump+' · '+date(r[0])+' · '+r.slice(4).map((v,i)=>(v==null?'—':v.toFixed(1))+' '+units[i]).join(' / '):
 'Нет замера'+(nearest?' · Ближайшая №'+nearest[2]+' в '+date(nearest[0]):'');
}
function move(ms){pos=ms;selectedKey=null;if(Math.abs(pos-center)>Number($('period').value)*500)center=pos;graph()}
$('number').onchange=e=>{selectedKey=e.target.value;graph()};
$('drive').onchange=$('channel').onchange=graph;$('period').onchange=()=>{center=pos;graph()};
$('prev').onclick=()=>move(pos-1000);$('next').onclick=()=>move(pos+1000);
$('point').oninput=e=>move(+e.target.value*1000);
$('plot').onclick=e=>move(center+Math.round((e.offsetX/e.target.clientWidth-.5)*Number($('period').value))*1000);
// Only immutable local snapshots. Each tab owns the cursor. No command transport.
function poll(file,delay,receive){
 let pending=null;
 function read(){
  if(!active||pending)return;
  const script=document.createElement('script'),epoch=gate.epoch;
  pending=script;script.src=file+'?v='+Date.now();
  const done=()=>{script.remove();if(script===pending)pending=null;clearTimeout(timer)};
  const timer=setTimeout(done,2500);
  script.onerror=script.onload=done;
  script.take=data=>{if(script===pending&&epoch===gate.epoch&&active)receive(data,epoch)};
  document.head.append(script);
 }
 read();setInterval(read,delay);
}
window.snapshot=data=>document.currentScript?.take(data);
let revision=0,archiveFresh=false,archivePage=0;
function receiveNow(data,epoch){
 if(!active||epoch!==gate.epoch)return;
 const legacy=Array.isArray(data);
 const now=Date.now(),mono=performance.now();
 independent=!legacy;
 if(legacy)modem.reset();
 else modem.accept(data?.service,now,mono);
 const frame=legacy?data:data?.plc;
 // Explicit loss is immediate. Silence uses the same 15 s deadline as the lab reader.
 if((!legacy&&frame===null)||Array.isArray(frame)&&frame[3]==='BAD')gate.reset();
 else gate.accept(frame,epoch,now,mono);
 show();
}
function receiveArchive(data){
 if(!data||!Number.isSafeInteger(data.at)||data.at>Date.now()||data.at<=revision||!Array.isArray(data.rows)||!Array.isArray(data.events))return;revision=data.at;feed=data.events;rows=data.rows.sort((a,b)=>a[0]-b[0]||a[1]-b[1]||a[2]-b[2]||a[3]-b[3]);
 show();
 if(page===2)list();if(page===3)graph();
}
if(document.documentElement.dataset.demo!=='true'){
 poll('NOW.JS',500,receiveNow);
 poll('PAST.JS',5000,receiveArchive);
}
setInterval(show,500);openPage(0);
