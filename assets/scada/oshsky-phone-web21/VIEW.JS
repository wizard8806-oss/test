'use strict';
const $=id=>document.getElementById(id), tabs=[...document.querySelectorAll('nav button')];
const gate=new Guard(), live=$('live'), warning=$('warning');
let painted="",page=0, feed=[], rows=[], selection, pos, center, selectedKey, active=true, lastCheck=performance.now();
const date=ms=>new Date(Number(ms)+10800000).toISOString().slice(0,23).replace('T',' ');
function box(parent,text,cls='',tag='div'){
 const el=document.createElement(tag);el.textContent=text;el.className=cls;parent.append(el);return el;
}
function openPage(n){
 page=n; tabs.forEach((el,i)=>el.setAttribute('aria-current',String(i===n)));
 $('events').hidden=n!==2;$('history').hidden=n!==3;
 if(n===2)list();if(n===3)graph();show();
}
tabs.forEach((el,i)=>el.onclick=()=>openPage(i));
function show(){
 const now=Date.now(),mono=performance.now();
 if(mono-lastCheck>3000) gate.reset();
 lastCheck=mono;
 const valid=active && gate.valid(now,mono);
 live.hidden=!valid||page>1;
 warning.hidden=page>1;
 if(!valid){
  painted="";live.replaceChildren();
  warning.style.animation='none';warning.style.visibility='visible';
  warning.textContent='Экран не обновляется · ожидаем новые пробы. '+(gate.time?'Последнее измерение '+date(gate.time)+' МСК. ':'')+'Проверьте связь и вернитесь на обзор.';
  return;
 }
 const f=gate.frame,age=Math.floor((now-gate.time)/1000);
 const key=page+':'+f[0]+':'+f[1]+':'+age;
 if(key===painted)return;
 painted=key;
 const ttl=Math.max(0,Math.min(15000-(now-gate.time),15000-(mono-gate.lastTick)));
 for(const el of [live,warning]){
  el.style.animation='none';el.style.visibility='';void el.offsetWidth;
  el.style.setProperty('--ttl',ttl+'ms');el.style.animation='';
 }
 warning.textContent='Экран не обновляется · '+date(gate.time)+' МСК. Вернитесь на обзор.';
 if(page>1)return;
 live.replaceChildren();
 box(live,'ПЛК · №'+f[1]+' · '+age+' с · '+date(gate.time).slice(11,19)+' МСК','good');
 const radio=f[12]==='RADIO'||/\b99\b/.test(f[7])?'нет данных':f[7];
 if(page===1){
  box(live,'Измерение · '+date(gate.time));box(live,'Серия '+f[0]);box(live,'Service · '+radio,'card');
  box(live,'Отдельная метка времени модема не поступает.');return;
 }
 const card=box(live,f[6],'','section');
 box(card,(f[12]==='PRESS'?'—':f[4])+' бар','','strong');
 box(card,'Принято '+(Number(f[5])/100).toFixed(2)+' бар');
 const grid=box(live,'','grid');
 for(let i=1;i<=4;i++){
  const fault=i===4&&f[12]==='FAULT4',lost=i===4&&f[12]==='LINK4';
  const b=box(grid,'ПЧ'+i+(fault?' · Код 9':''),fault||lost?'bad':'','button');
  box(b,lost?'Нет данных':f[i+7]);b.onclick=()=>{$('drive').selectedIndex=i-1;openPage(2)};
 }
 box(live,'Service · '+radio);
}
function reset(){gate.reset();active=!document.hidden;show()}
document.addEventListener('visibilitychange',reset);
window.onpagehide=()=>{active=false;gate.reset();show()};window.onpageshow=reset;
function list(){
 const target=$('events');target.replaceChildren();box(target,'Архив · время МСК');
 for(const e of feed){
  const b=box(target,(e[1]?'ПЧ'+e[1]:'Станция')+' · '+(e[2]==='FAULT'?'Код '+e[3]:({SERVICE:'Связь с модемом',PRESSURE:'Давление',NO_REPLY:'Нет данных ПЧ4'}[e[2]]||e[2]))+' · '+(e[5]?'Завершено':'Активно'),'card','button');
  box(b,date(e[4])+' · ID '+e[0]);box(b,e[5]?'Восстановление '+date(e[5])+' · '+((e[5]-e[4])/1000).toFixed(1)+' с':'Ожидается восстановление');
  box(b,e[6]?'Квитировано '+date(e[6]):'Квитирование не зарегистрировано','','small');
  b.onclick=()=>{selection=e[0];center=pos=Math.floor(e[4]/1000)*1000;selectedKey=null;openPage(3)};
 }
}
function graph(){
 const ev=selection==null?feed[0]:feed.find(e=>e[0]===selection);
 if(!ev){$('episode').textContent=selection==null?'Ожидание архива':'Событие вне последних 100. Оставлен прежний срез';return}
 selection=ev[0];if(pos==null)pos=center=Math.floor(ev[4]/1000)*1000;
 $('episode').textContent='ID '+selection+' · '+date(ev[4]);
 const span=Number($('period').value)*500,lo=center-span,hi=center+span;
 const pump=$('drive').selectedIndex+1, ch=$('channel').selectedIndex+4;
 const data=rows.filter(r=>r[3]===pump&&r[0]>=lo&&r[0]<=hi);
 const scale=$('point');scale.min=lo/1000;scale.max=hi/1000;scale.value=pos/1000;
 const ctx=$('plot').getContext('2d'),x=t=>700*(t-lo)/(hi-lo);
 ctx.clearRect(0,0,700,260);
 let prior=null,max=data.reduce((a,r)=>Math.max(a,r[ch]||0),1);
 ctx.strokeStyle='#86dcff';ctx.lineWidth=3;ctx.fillStyle='#86dcff';
 for(const r of data){
  if(r[ch]==null){prior=null;continue}
  const y=240-r[ch]*210/max;
  if(prior&&prior[1]===r[1]&&r[0]-prior[0]<2000){
   ctx.beginPath();ctx.moveTo(x(prior[0]),240-prior[ch]*210/max);ctx.lineTo(x(r[0]),y);ctx.stroke();
  }
  ctx.fillRect(x(r[0])-2,y-2,4,4);prior=r;
 }
 $('axis').textContent=date(lo).slice(11,19)+' — '+date(hi).slice(11,19)+' · '+$('channel').selectedOptions[0].text+' · 0–'+max+(ev[4]>=lo&&ev[4]<=hi?' · событие красным':' · событие за пределами окна');
 if(ev[4]>=lo&&ev[4]<=hi){ctx.fillStyle='#ff7272';ctx.fillRect(x(ev[4])-2,0,4,26)}
 ctx.fillStyle='#ffb458';ctx.fillRect(x(pos),28,3,232);
 const exact=cursor(data,pos),sel=$('number');sel.replaceChildren();sel.hidden=!exact.length;
 for(const r of exact){const o=new Option('№'+r[2]+' · '+r[1],r[1]+'/'+r[2]);sel.add(o);if(o.value===selectedKey)sel.value=o.value}
 $('info').textContent='Курсор '+date(pos)+' · '+exact.length+' проб';
 const r=exact[sel.selectedIndex],nearest=rows.filter(r=>r[3]===pump).reduce((a,b)=>!a||Math.abs(b[0]-pos)<Math.abs(a[0]-pos)?b:a,null);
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
poll('NOW.JS',500,(data,k)=>{if(gate.accept(data,k,Date.now(),performance.now()))show()});
let revision=0;
poll('PAST.JS',5000,data=>{
 if(data.at<=revision)return;revision=data.at;feed=data.events;rows=data.rows;
 $('status').textContent='Архив · '+feed.length+' событий · '+date(revision).slice(11,19);
 if(page===2)list();if(page===3)graph();
});
setInterval(show,500);openPage(0);
