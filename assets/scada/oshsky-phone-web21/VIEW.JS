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
  b.onclick=()=>{follow=false;selection=e[0];if(e[1]>=1&&e[1]<=4)$('drive').selectedIndex=e[1]-1;center=pos=Math.floor(e[4]/1000)*1000;selectedKey=null;openPage(3)};
 }
}
// A moving right edge is used only in the latest view. Any cursor action pins
// the visible interval. An event ID stays selected even when it is evicted.
let follow=true;
const chartColors={4:'#ffbf70',5:'#cca7ff',6:'#68c7ff',7:'#5be2bf'};
const units=['Гц','А','бар','бар'];
const seconds=ms=>Math.floor(ms/1000)*1000;
function latest(){
 selection=null;selectedKey=null;follow=true;center=pos=null;
 openPage(3);
}
$('recent').onclick=latest;
$('backEvents').onclick=()=>openPage(2);
$('atEvent').onclick=()=>{
 const ev=feed.find(e=>e[0]===selection);
 if(!ev)return;
 if(ev[1]>=1&&ev[1]<=4)$('drive').selectedIndex=ev[1]-1;
 center=seconds(ev[4]);move(center);
};
function emptyGraph(message){
 $('episode').textContent=message;
 for(const id of ['point','prev','next','atEvent'])$(id).disabled=true;
 for(const id of ['legend','axis','info','values','number','minute','gaps','gapNotice'])$(id).replaceChildren();
 $('number').hidden=$('gaps').hidden=true;
 const plot=$('plot');
 plot.getContext('2d').clearRect(0,0,plot.width,plot.height);
}
function consecutive(a,b){
 return a&&a[1]===b[1]&&a[2]+1===b[2]&&b[0]>a[0]&&b[0]-a[0]<2000;
}
// Only mark bounded missing seconds. A valid zero, the time outside the
// captured series and the transition between two series are not outages.
function missingRanges(data,columns){
 const gaps=[];
 let previous,missing;
 for(let i=0;i<data.length;i++){
  const r=data[i];
  if(previous&&previous[1]===r[1]&&r[0]>previous[0]){
   if(r[0]-previous[0]>=2000){
    gaps.push({start:previous[0]+1000,end:r[0]-1000,label:'Нет проб'});
    missing=null;
   }
  }else missing=null;
  const duplicate=data[i-1]?.[0]===r[0]||data[i+1]?.[0]===r[0];
  const absent=columns.filter(ch=>r[ch]==null);
  if(absent.length&&!duplicate){
   const label='Нет '+absent.map(ch=>['частоты','тока','давления','уставки'][ch-4]).join(', ');
   if(missing&&missing.label===label&&consecutive(previous,r))missing.end=r[0];
   else{missing={start:r[0],end:r[0],label};gaps.push(missing)}
  }else missing=null;
  previous=r;
 }
 return gaps;
}
function plotValue(value,column){
 if(value==null)return '—';
 const places=column>=6&&Math.round(value*100)%10!==0?2:1;
 return value.toFixed(places);
}
function drawPlot(data,lo,hi,columns,event,selected){
 const plot=$('plot'),ctx=plot.getContext('2d'),legend=$('legend');
 const pair=columns.length>1;
 legend.replaceChildren();
 for(const ch of columns){
  const card=box(legend,'');
  card.style.color=chartColors[ch];
  box(card,['Частота','Ток','Давление','Уставка'][ch-4],ch===7?'dashed':'','span');
  box(card,plotValue(selected?.[ch],ch).replace('.',',')+' '+units[ch-4],'','strong');
 }
 const w=plot.width,h=plot.height,left=76,right=w-12;
 const x=t=>left+(right-left)*(t-lo)/(hi-lo);
 const gaps=missingRanges(data,columns);
 ctx.clearRect(0,0,w,h);
 ctx.fillStyle='#4c3436';
 for(const gap of gaps){
  const a=x(gap.start-500),b=x(gap.end+500);
  ctx.fillRect(Math.max(a,left),0,Math.max(2,Math.min(right,b)-Math.max(a,left)),h);
 }
 function lane(channels,top,bottom){
  let low=Infinity,high=-Infinity;
  for(const row of data)for(const ch of channels){
   if(Number.isFinite(row[ch])){
    low=Math.min(low,row[ch]);high=Math.max(high,row[ch]);
   }
  }
  if(!Number.isFinite(low))low=high=0;
  const pressure=channels[0]>=6;
  const step=pressure ? .1 : 5;
  const min=pressure?Math.max(0,Math.floor(low/step-1)*step):0;
  const max=Math.max(min+step,Math.ceil(high/step+(pressure?1:0))*step);
  const y=v=>bottom-(v-min)/(max-min)*(bottom-top);
  ctx.font='23px Arial';ctx.textAlign='right';ctx.textBaseline='middle';
  ctx.strokeStyle='#2a4356';ctx.lineWidth=1.5;
  for(const tick of [min,(min+max)/2,max]){
   ctx.beginPath();ctx.moveTo(left,y(tick));ctx.lineTo(right,y(tick));ctx.stroke();
  }
  ctx.fillStyle='#bfd0db';
  const fmt=n=>n.toFixed(pressure?1:0).replace('.',',');
  ctx.fillText(fmt(max),left-12,top);ctx.fillText(fmt(min),left-12,bottom);
  ctx.fillText(units[channels[0]-4],left-12,(bottom+top)/2);
  for(const ch of channels){
   ctx.beginPath();ctx.strokeStyle=ctx.fillStyle=chartColors[ch];
   ctx.lineWidth=ch===7?3:4;ctx.lineJoin='round';
   if(ch===7)ctx.setLineDash([13,8]);
   let prev;
   for(const r of data){
    if(!Number.isFinite(r[ch])){prev=null;continue}
    if(consecutive(prev,r))ctx.lineTo(x(r[0]),y(r[ch]));
    else{
     ctx.moveTo(x(r[0]),y(r[ch]));
     ctx.fillRect(x(r[0])-2,y(r[ch])-2,4,4);
    }
    prev=r;
   }
   ctx.stroke();ctx.setLineDash([]);
  }
 }
 if(pair){lane([6,7],23,174);lane([4],220,h-23)}
 else lane(columns,25,h-25);
 if(event&&lo<=event[4]&&event[4]<=hi){
  ctx.fillStyle='#ff8675';ctx.fillRect(x(event[4])-6,0,12,18);
 }
 ctx.fillStyle='#fafafa';ctx.fillRect(x(pos)-1.5,0,3,h);
 const axis=$('axis');axis.replaceChildren();
 box(axis,date(lo).slice(11,19),'','span');
 if(gaps.length)box(axis,'Есть пропуски','loss','span');
 box(axis,date(hi).slice(11,19),'','span');
 const activeGap=gaps.find(g=>g.start<=pos&&pos<=g.end);
 $('gapNotice').textContent=activeGap?activeGap.label+' · '+((activeGap.end-activeGap.start)/1000+1)+' с в этом интервале':'';
 const picker=$('gaps');
 picker.hidden=!gaps.length;
 picker.replaceChildren(new Option('Перейти к пропуску · '+gaps.length,''));
 for(const {start,end,label} of gaps){
  picker.add(new Option(date(start).slice(11,19)+' · '+label+' · '+((end-start)/1000+1)+' с',String(start)));
 }
}
function graph(){
 const ev=selection==null?null:feed.find(e=>e[0]===selection);
 $('eventActions').hidden=selection==null;
 $('recent').disabled=follow&&selection==null;
 const recent=$('recent');
 recent.textContent=recent.disabled?(archiveFresh?'Конец архива':'Нет обновлений'):'К последней пробе';
 recent.classList.toggle('bad',recent.disabled&&!archiveFresh);
 if(selection!=null&&!ev)return emptyGraph('Событие отсутствует в выборке');
 if(!ev&&!rows.length)return emptyGraph(revision?'Нет записей за период':'Ожидание архива');
 $('atEvent').disabled=!ev;
 const pump=$('drive').selectedIndex+1;
 const combo=$('channel').selectedIndex===4;
 const ch=combo?4:$('channel').selectedIndex+4;
 const span=Number($('period').value)*500;
 if(!ev&&follow){
  pos=seconds(rows.at(-1)[0]);center=pos-span;
 }
 const lo=center-span,hi=center+span;
 const details=$('episode');
 if(ev){
  details.className='';
  details.textContent=(ev[1]?'ПЧ'+ev[1]:'Станция')+' · ID '+selection+' · '+date(ev[4])+' МСК · график ПЧ'+pump;
  box(details,kind(ev)+' · '+resolution(ev));box(details,ack(ev),'','small');
  box(details,archiveCheck(),archiveFresh?'good':'bad','div');
 }else{
  details.textContent=(follow?'Последняя запись · ':'Выбрано время · ')+date(pos).slice(0,19);
  details.className='caption';
 }
 const data=rows.filter(r=>r[3]===pump&&r[0]>=lo&&r[0]<=hi);
 const scale=$('point');scale.disabled=false;scale.min=lo/1000;scale.max=hi/1000;scale.value=pos/1000;
 $('prev').disabled=false;$('next').disabled=follow;
 const exact=cursor(data,pos);
 const chosen=selectedKey?exact.find(r=>r[1]+'/'+r[2]===selectedKey):exact[0];
 drawPlot(data,lo,hi,combo?[6,7,4]:[ch],ev,chosen);
 const minute=Math.floor(pos/60000)*60000;
 const bucket=rows.filter(r=>r[3]===pump&&r[0]>=minute&&r[0]<minute+60000);
 const values=bucket.filter(r=>r[ch]!=null);
 const complete=values.length===60&&values.every((r,i)=>r[0]===minute+1000*i&&r[1]===values[0][1]&&r[2]===values[0][2]+i);
 $('minute').textContent=date(minute).slice(11,16)+' · '+(complete?'Полная минута':'Неполная минута')+
  ' · максимум '+(combo?'частоты ':'')+(values.length?values.reduce((a,r)=>Math.max(a,r[ch]),-Infinity)+' '+['Гц','А','бар','бар'][ch-4]:'—');
 const sel=$('number');sel.replaceChildren();sel.hidden=!exact.length||(exact.length===1&&!!chosen);
 for(const r of exact){const o=new Option('№'+r[2]+' · '+r[1],r[1]+'/'+r[2]);sel.add(o);if(o.value===selectedKey)sel.value=o.value}
 if(selectedKey&&!chosen){
  sel.selectedIndex=-1;
  $('info').textContent='Выбранная проба отсутствует · '+date(pos);
  $('values').textContent='Выберите другую пробу';return;
 }
 $('info').textContent='Курсор · '+date(pos).slice(11,19)+' МСК'+(exact.length>1?' · '+exact.length+' проб':chosen?' · №'+chosen[2]:'');
 const r=chosen,nearest=!r&&rows.filter(r=>r[3]===pump&&r[ch]!=null).reduce((a,b)=>!a||Math.abs(b[0]-pos)<Math.abs(a[0]-pos)?b:a,null);

 $('values').textContent=r?'ПЧ'+pump+' · '+date(r[0])+' · '+r.slice(4).map((v,i)=>plotValue(v,i+4)+' '+units[i]).join(' / '):
 'Нет замера'+(nearest?' · Ближайшая №'+nearest[2]+' в '+date(nearest[0]):'');
}
function move(ms){follow=false;pos=ms;selectedKey=null;if(Math.abs(pos-center)>Number($('period').value)*500)center=pos;graph()}
$('number').onchange=e=>{selectedKey=e.target.value;graph()};
$('gaps').onchange=e=>{if(e.target.value)move(Number(e.target.value))};
$('drive').onchange=$('channel').onchange=graph;$('period').onchange=()=>{center=pos;graph()};
$('prev').onclick=()=>move(pos-1000);$('next').onclick=()=>move(pos+1000);
$('point').oninput=e=>move(+e.target.value*1000);
$('plot').onclick=e=>{
 if($('point').disabled)return;
 const rect=e.currentTarget.getBoundingClientRect();
 const px=(e.clientX-rect.left)/rect.width*e.currentTarget.width;
 const ratio=Math.min(1,Math.max(0,(px-76)/(e.currentTarget.width-88)));
 move(center+Math.round((ratio-.5)*Number($('period').value))*1000);
};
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
