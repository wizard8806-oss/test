let selection='hour', historyData=null, request=0;
let detailRequest=0, endOfDetail=null;
function clearDetail(){
  detailRequest++;
  endOfDetail=null;
  el('detailBox').open=false;
  hidden('detailBox',true);
  el('values').replaceChildren();
  el('detailTitle').textContent='Пробы за последние 8 минут';
  el('detailNote').textContent='';
}
async function loadDetail(){
  if(!historyData || !el('detailBox').open)return;
  const token=++detailRequest;
  const id=el('station').value, until=endOfDetail??historyData.until;
  const i=el('signal').selectedIndex;
  el('values').replaceChildren();
  hidden('samples',true);
  el('detailNote').textContent='Загрузка проб…';
  try{
    const res=await fetch('/samples/'+id+'/'+until,{headers:viewHeaders,cache:'no-store',redirect:'error',
      signal:AbortSignal.timeout(8000)});
    if(token!==detailRequest)return;
    if(res.status===401)return gate('Сеанс завершён. Войдите снова.');
    if(!res.ok)throw Error();
    const result=await res.json();
    if(token!==detailRequest)return;
    el('units').textContent=i<2?'бар':'Гц';
    let previous=null;
    for(const row of result.rows){
      if(previous && previous-row.at>=15000){
        cell(cell(el('values'),'tr',''),'td','Перерыв в показаниях','interruption').colSpan=3;
      }
      previous=row.at;
      const tr=cell(el('values'),'tr','');
      cell(tr,'td',row.pc??'—');
      cell(tr,'td',row.counter??'—');
      const v=row.values[i];
      cell(tr,'td',v===null?'Нет данных':(v/(i<2?100:10)).toFixed(i<2?2:1).replace('.',','));
    }
    hidden('samples',!result.rows.length);
    el('detailNote').textContent=result.rows.length?
      localTime(result.from,true)+' – '+localTime(result.until,true)+(result.truncated?' · последние 640 проб':''):
      'Проб в этом интервале нет.';
    el('samples').parentElement.scrollTop=0;
  }catch{
    if(token===detailRequest)el('detailNote').textContent='Не удалось получить пробы. Обновите период.';
  }
}
el('detailBox').ontoggle=loadDetail;
const clearHistory=()=>{
  clearDetail();
  request++;historyData=null;
  el('events').replaceChildren();
  el('range').textContent='';
  el('eventCount').textContent='Последние события';
  el('plot').width=1;
};
function localTime(ms,long=false){
  const t=new Date(ms);
  const short=t.toLocaleTimeString('ru-RU',{hour:'2-digit',minute:'2-digit'});
  return long?t.toLocaleDateString('ru-RU',{month:'2-digit',day:'2-digit'})+' '+short:short;
}
function draw(touch){
  if(!historyData)return;
  const {points,from,until,step}=historyData;
  const i=el('signal').selectedIndex;
  const scale=i<2?100:10;
  const units=i<2?' бар':' Гц';
  const label=v=>(v/scale).toFixed(i<2?2:1).replace('.',',');
  const rows=points.filter(r=>r.signals[i]);
  const c=el('plot'), dpr=window.devicePixelRatio||1;
  const w=c.clientWidth,h=c.clientHeight;
  c.width=w*dpr;c.height=h*dpr;
  const g=c.getContext('2d');
  g.scale(dpr,dpr);
  if(!rows.length){
    el('range').textContent='Нет достоверных значений за этот период.';
    c.hidden=true;return;
  }
  c.hidden=false;
  hidden('detailBox',false);
  const max=Math.max(...rows.map(r=>r.signals[i][1])),min=Math.min(...rows.map(r=>r.signals[i][0]));
  const margin=Math.max((max-min)*.15,scale*.1);
  const bottom=Math.max(0,min-margin),top=max+margin;
  const px=t=>43+(w-47)*(t-from)/(until-from);
  const py=v=>18+(h-50)*(1-(v-bottom)/(top-bottom));
  g.font='11px system-ui';g.fillStyle='#afc4d3';
  for(let j=0;j<4;j++){
    const v=bottom+j*(top-bottom)/3;
    g.fillText(label(v),0,py(v)+4);
    g.fillStyle='#284154';g.fillRect(43,py(v),w-47,1);g.fillStyle='#afc4d3';
  }
  for(let j=0;j<3;j++){
    const t=from+j*(until-from)/2;
    g.textAlign=['left','center','right'][j];
    g.fillText(localTime(t,selection!=='hour'),px(t),h-7);
  }
  // Preserve gaps. A point is one time bucket, the stroke gives its min–max.
  let previous=null;
  g.strokeStyle=i===0?'#79d3ff':'#61e2c3';g.lineWidth=1.6;
  for(const row of rows){
    const [low,high,avg,n]=row.signals[i],x=px((row.start+row.end)/2);
    const full=!row.gap && n===row.count && row.good===row.count;
    g.beginPath();g.moveTo(x,py(low));g.lineTo(x,py(high));
    if(previous && full && row.start-previous.end<15000){
      g.moveTo(previous.x,previous.y);g.lineTo(x,py(avg));
    }
    g.stroke();
    g.fillStyle=g.strokeStyle;g.fillRect(x-1,py(avg)-1,2,2);
    previous=full?{x,y:py(avg),end:row.end}:null;
  }
  const selected=el('range');
  if(touch==null){
    selected.textContent='Мин. '+label(min)+units+' · Макс. '+label(max)+units;
  }else{
    const at=from+Math.max(0,Math.min(1,(touch-43)/(w-47)))*(until-from);
    const bucketEnd=Math.min(until,from+(Math.floor((at-from)/step)+1)*step-1);
    endOfDetail=Math.min(until,bucketEnd+(480000-step)/2);
    el('detailTitle').textContent='Пробы вокруг '+localTime(at,true);
    if(el('detailBox').open)loadDetail();
    else el('detailBox').open=true;
    const point=rows.find(r=>Math.floor((at-from)/step)===Math.floor((r.start-from)/step));
    if(!point){selected.textContent='Пробел в архиве';return;}
    const [low,high,avg,n]=point.signals[i];
    selected.textContent=localTime(point.start,true)+' · '+(low===high?label(avg):label(low)+'–'+label(high))+units+(point.gap || n<point.count?' · есть пропуски':'');
    g.fillStyle='#edf7ff';g.fillRect(px(point.start),12,1,h-38);
  }
}
async function loadHistory(){
  clearHistory();
  const token=request;
  const id=el('station').value;
  hidden('history',false);el('plot').hidden=true;
  el('range').textContent='Загрузка архива…';
  try{
    const response=await fetch('/archive/'+id+'/'+selection,{headers:viewHeaders,cache:'no-store',redirect:'error',signal:AbortSignal.timeout(8000)});
    if(token!==request)return;
    if(response.status===401)return gate('Сеанс завершён. Войдите снова.');
    if(!response.ok)throw Error();
    const result=await response.json();
    if(token!==request)return;
    historyData={...result,received:performance.now()};el('plot').hidden=false;
    el('eventCount').textContent=result.events.length?'Последние события ('+result.events.length+')':'Нет событий за этот период';
    for(const item of result.events)cell(el('events'),'p',localTime(item.at,true)+' · '+item.event);
    draw();
  }catch{
    if(token===request)el('range').textContent='Архив недоступен. Выберите период повторно.';
  }
}
for(const button of el('periods').querySelectorAll('button')){
  button.onclick=()=>{
    selection=button.dataset.span;
    for(const b of el('periods').querySelectorAll('button'))b.setAttribute('aria-pressed',String(b===button));
    loadHistory();
  };
}
el('signal').onchange=()=>{clearDetail();el('plot').hidden=false;draw();};
el('plot').onclick=e=>draw(e.clientX-el('plot').getBoundingClientRect().left);
window.addEventListener('resize',()=>draw());
