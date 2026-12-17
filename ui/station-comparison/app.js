'use strict';
const {kits, inventory, format, history: recorded} = JSON.parse(document.querySelector('#payload').textContent);
const $ = selector => document.querySelector(selector);
const escapeText = text => String(text).replace(/[&<>"']/g, c => ({
  '&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'
}[c]));
const icon = id => '<svg aria-hidden="true"><use href="#'+id+'"/></svg>';
const number = (value, digits=0) => value.toLocaleString('ru-RU',{maximumFractionDigits:digits});
const storageKey = 'preview-station-drafts-v1-' + inventory;
const kit = code => kits.find(k => k.kit === code);
const normalize = name => name.trim().replace(/\s+/gu,' ');
const initial = [{kit:kits[0].kit, name:'Ошский'}, {kit:kits[1].kit, name:'Стенд'}];
const scenarios = {
  normal:'Штатная работа', field:'Задержка ПЛК', radio:'Нет ответа модема',
  both:'Общая пауза', restored:'После восстановления'
};
const metrics = {
  plc:['Обновления ПЛК','Интервал между изменениями счётчика ПЛК','с'],
  reply:['Отклик','От отправки запроса до ответа','мс'],
  wait:['Паузы','От ответа до следующего запроса','мс'],
  signal:['Сигнал','Уровень сигнала модема','CSQ']
};
let view='compare', scenario='field', metric='plc', rows=initial.slice(), plot=null, pairFile=null;
const dialog=$('#wizard');

function validName(name, others) {
  if (!name || name.length>42 || /[\p{C}]/u.test(name)) return 'Укажите название длиной от 1 до 42 символов.';
  if (others.some(s=>s.name.toLowerCase()===name.toLowerCase())) return 'Такое название уже занято. Укажите другое.';
  return '';
}
function load() {
  try {
    const saved=JSON.parse(localStorage.getItem(storageKey));
    if (!Array.isArray(saved) || !initial.every((s,i)=>saved[i]?.kit===s.kit && saved[i].name===s.name)) return;
    const clean=[];
    for (const s of saved) {
      if (!kit(s.kit) || clean.some(x=>x.kit===s.kit) || validName(s.name,clean) || normalize(s.name)!==s.name) return;
      clean.push({kit:s.kit,name:s.name});
    }
    rows=clean;
  } catch { /* Temporary file viewers need no browser storage. */ }
}
function save(message) {
  try { localStorage.setItem(storageKey,JSON.stringify(rows)); }
  catch { message+=' Хранение в браузере недоступно. Скачайте черновик.'; }
  render('catalog');
  $('#notice').textContent=message;
}
function buttons(values, attr, active) {
  return Object.entries(values).map(([key,value])=>
    '<button data-'+attr+'="'+key+'" aria-pressed="'+(active===key)+'">'+
    (Array.isArray(value)?value[0]:value)+'</button>').join('');
}
function notice(text, warning=false) {
  return '<div class="explain'+(warning?' warn':'')+'">'+icon(warning?'warn':'info')+'<div>'+text+'</div></div>';
}
function badge(text, kind='') {
  return '<span class="badge '+kind+'">'+icon(kind==='pending'?'time':kind?'warn':'check')+text+'</span>';
}

// These values describe an exercise. New kits never inherit another station's samples.
function sample(station) {
  const field=station.kit===initial[0].kit;
  if (!field && station.kit!==initial[1].kit) return null;
  const delayed=scenario==='both' || field && scenario==='field';
  const noRadio=!field && scenario==='radio', oldPressure=field && scenario==='restored';
  const age=delayed?(field?19:17):field?5:3;
  return {field, age, stale:age>=15, radio:noRadio?null:(field?4:6),
    signal:noRadio?null:(field?21:14), mode:field?'Авто':'Стоп', volts:field?'11,9':'12,1',
    oldPressure, pressure:oldPressure?'Устарело':field?'3,9 бар':'Нет датчика', pumps:field?'2 из 4 в работе':'ПЧ1 остановлен'};
}
function state(s) {
  if (!s) return badge('Ждёт проверки','pending');
  if (s.stale) return badge('ПЛК без обновлений','warn');
  if (s.radio===null) return badge('Модем не ответил','warn');
  if (s.oldPressure) return badge('Давление устарело','warn');
  return badge('ПЛК обновляется');
}
function signal(value) {
  if (value===null || value===99) return '—';
  return value+'<span class="signal" aria-hidden="true">'+[1,9,17,25].map((n,i)=>
    '<i style="height:'+(6+5*i)+'px" class="'+(value>=n?'lit':'')+'"></i>').join('')+'</span>';
}
function card(station, index) {
  const s=sample(station);
  const reading=(title,value,hint,warn)=>'<div><dt>'+title+'</dt><dd class="'+(warn?'warn':'')+'">'+value+
    '</dd><span class="hint">'+hint+'</span></div>';
  const seconds=n=>n===null?'—':n+' <small>с</small>';
  return '<section class="panel card '+(index?'second':'')+'"><div class="row"><div><div class="station-label">'+
    (s.field?'ОБЪЕКТ':'КОНТРОЛЬНЫЙ СТЕНД')+'</div><h2 class="station-name">'+escapeText(station.name)+'</h2></div>'+state(s)+'</div>'+
    '<dl class="readings">'+reading('Счётчик ПЛК',seconds(s.age),'без изменения',s.stale)+
    reading('Опрос модема',seconds(s.radio),s.radio===null?'нет ответа':'назад',s.radio===null)+
    reading('Сигнал · CSQ',signal(s.signal),s.radio===null?'нет показаний':'4G · '+s.volts+' В',false)+'</dl>'+
    '<div class="process">'+(s.stale?'Текущий режим, давление и работа насосов неизвестны.':
    '<span>Режим <b>'+s.mode+'</b></span><span>Давление <b>'+s.pressure+'</b></span><b>'+s.pumps+'</b>')+'</div></section>';
}
function demoSeries(index) {
  const base= (v,a,f) => Array.from({length:60},(_,i)=>Math.round(v+a*(Math.sin(i*f)+.5*Math.cos(i*2.34)+.28*Math.sin(i*.41))));
  const series=index?{plc:base(5100,760,.79),reply:base(528,36,.53),wait:base(1150,114,.74),signal:base(14,1,.4)}
    :{plc:base(7800,1140,.58),reply:base(332,41,.65),wait:base(1370,192,.81),signal:base(21,1,.31)};
  const fieldLoss=!index && ['field','restored'].includes(scenario);
  if (fieldLoss || scenario==='both') {
    const i=scenario==='both'?42:40;
    series.plc[i]=index?17400:21375;
    if (fieldLoss) series.reply[i-1]=4132;
    else series.wait[i-1]=index?12300:12100;
    if (scenario!=='restored') series.plc[59]=null;
  }
  if (index && scenario==='radio') series.signal.fill(null,56);
  return series;
}
function compare() {
  const pair=initial;
  const [field,bench]=pair.map(s=>'<b>'+escapeText(s.name)+'</b>');
  const messages={
    normal:'Счётчики обеих станций меняются. Более сильный сигнал сам по себе не гарантирует быстрый ответ.',
    field:field+' — модем отвечает, но данные ПЛК устарели. '+bench+' обновляется. Проверьте основной канал объекта.',
    radio:bench+' — служебный опрос модема не получил ответа. Показания ПЛК продолжают обновляться.',
    both:'Оба счётчика задержались одновременно. Проверьте общие участки пути, включая ПК, сеть и шлюз. Причина пока неизвестна.',
    restored:'Оба счётчика снова меняются. '+field+' — после перерыва давление ещё не обновилось. Прежнее значение скрыто.'
  };
  plot=pair.map((r,i)=>({name:r.name,data:demoSeries(i)}));
  return '<div class="bar"><span>Сценарий</span>'+buttons(scenarios,'scenario',scenario)+'</div>'+
    '<div class="cards">'+pair.map(card).join('')+'</div>'+notice(messages[scenario],scenario!=='normal')+graph();
}
function graph() {
  return '<section class="panel graph"><div class="graph-head"><h2>Связь за 15 минут</h2>'+
    '<div class="tabs">'+buttons(metrics,'metric',metric)+'</div></div><div id="legend" class="legend"></div>'+
    '<div id="chart" tabindex="0" aria-label="График. Используйте стрелки для просмотра значений."></div><div class="foot" id="foot"></div></section>';
}
function timeAt(i) {
  const base=view==='pair'?pairFile[0].startMsk.slice(11,19):view==='history'?'16:24:10':'12:00:00';
  const [h,m,s]=base.split(':').map(Number);
  const secs=(h*3600+m*60+s+i*15)%86400;
  return [Math.floor(secs/3600),Math.floor(secs/60)%60,secs%60].map(x=>String(x).padStart(2,'0')).join(':');
}
function display(n) {
  if (n===null) return 'нет данных';
  if (metric==='plc') return number(n/1000,3)+' с';
  return number(n)+(metric==='signal'?'':' мс');
}
function draw() {
  if (!plot || !$('#chart')) return;
  const host=$('#chart'), colors=['var(--accent)','var(--blue)'];
  const sets=plot.map(p=>p.data[metric]);
  const max=Math.max(1,...sets.flat().filter(v=>v!==null));
  const top=metric==='plc'?Math.max(24000,Math.ceil(max/4000)*4000):metric==='signal'?32:Math.ceil(max/400)*400;
  const narrow=host.clientWidth<600;
  $('#legend').innerHTML=plot.map((p,i)=>'<span class="key"><i class="marker '+(i?'blue':'')+'"></i>'+escapeText(p.name)+
    '</span>').join('')+'<span class="hint">'+metrics[metric][1]+' · '+metrics[metric][2]+'</span>';
  host.innerHTML='<svg aria-hidden="true"></svg>';
  const svg=host.firstElementChild,w=host.clientWidth,h=svg.clientHeight,l=metric==='plc'||metric==='signal'?26:48;
  const width=w-l-9, bottom=h-25;
  const x=n=>l+width*n/60, y=n=>bottom-(bottom-10)*n/top;
  let g='';
  const line=(a,b,c,d,stroke,style='')=>'<line x1="'+a+'" x2="'+c+'" y1="'+b+'" y2="'+d+'" stroke="'+stroke+'" '+style+'/>';
  const text=(a,b,t,anchor='middle',clazz='')=>'<text x="'+a+'" y="'+b+'" text-anchor="'+anchor+'" class="'+clazz+'">'+t+'</text>';
  for (let i=0;i<=4;i++) {
    let value=top*i/4;
    g+=line(l,y(value),w-9,y(value),'var(--line)')+text(l-8,y(value)+4,number(metric==='plc'?value/1000:value),'end');
  }
  for (let i=0;i<=60;i+=narrow?20:12)
    g+=text(x(i),h-3,timeAt(i).slice(0,view==='compare'?5:8),i===0?'start':i===60?'end':'middle');
  if (metric==='plc') {
    g+=line(l,y(15000),w-9,y(15000),'var(--amber)','stroke-dasharray="6 6"')+
      text(l+5,y(15000)-5,'Порог 15 с','start','limit');
  }
  sets.forEach((values,i)=>{
    let d='', peaks='';
    values.forEach((v,j)=>{
      if (v===null) return;
      let a=x(j+.5),b=y(v);
      d+=(j && values[j-1]!==null?' L':' M')+a+','+b;
      const warn=metric==='plc' && v>=15000;
      if (warn || j===values.length-1 || values[j+1]===null || values[j-1]==null)
        peaks+='<circle cx="'+a+'" cy="'+b+'" r="'+(warn?4.5:3)+'" fill="'+(warn?'var(--amber)':colors[i])+'" stroke="var(--panel)" stroke-width="1.3"/>';
    });
    g+='<path d="'+d+'" stroke="'+colors[i]+'" stroke-width="2.2" fill="none"/>'+peaks;
  });
  svg.innerHTML=g;
  $('#foot').textContent=(metric==='signal'?'Последняя проба за каждые 15 с. Уровень TELEOFIS от 0 до 32.':
    'Максимум за каждые 15 с.'+(metric==='plc'?' Учитываются завершённые интервалы.':''))+
    ' Пропуски показаны разрывом. Время московское.';
  let pos=40;
  function hide(){ host.querySelectorAll('.tooltip,.cursor').forEach(el=>el.remove()); }
  function show(n) {
    hide(); pos=Math.min(59,Math.max(0,n));
    const a=x(pos+.5);
    host.insertAdjacentHTML('beforeend','<span class="cursor" style="left:'+a+'px"></span><div class="tooltip" role="status"><b>'+
      timeAt(pos)+' – '+timeAt(pos+1)+'</b>'+plot.map((p,i)=>'<div style="color:'+colors[i]+'">'+escapeText(p.name)+' · '+
      display(sets[i][pos])+'</div>').join('')+'</div>');
    const tip=host.lastElementChild;
    tip.style.left=Math.max(0,Math.min(w-tip.offsetWidth,a>w/2?a-tip.offsetWidth-9:a+9))+'px';
  }
  host.onpointermove=e=>show(Math.floor((e.clientX-host.getBoundingClientRect().left-l)/width*60));
  host.onpointerleave=hide; host.onblur=hide;
  host.onkeydown=e=>{
    if (e.key==='Escape') hide();
    if (e.key==='ArrowRight' || e.key==='ArrowLeft') {e.preventDefault(); show(pos+(e.key==='ArrowRight'?1:-1));}
  };
}
function historyView() {
  plot=[{name:'Стенд Ошского',data:recorded.series}];
  const stat=(label,value,detail)=>'<dl class="panel"><dt>'+label+'</dt><dd>'+value+'</dd><small>'+detail+'</small></dl>';
  return '<div class="history-stats">'+
    stat('Без обновлений ПЛК',number(recorded.plc.maximum/1000,3)+' с','максимум из '+recorded.plc.n+' интервалов')+
    stat('Ответ на запрос',number(recorded.reply.median)+' мс','медиана по '+number(recorded.reply.n)+' ответам')+
    stat('Пауза после ответа',number(recorded.wait.maximum/1000,3)+' с','наибольшее ожидание')+
    stat('Уровень сигнала',recorded.signal.join('–'),'шкала TELEOFIS')+'</div>'+
    notice('За 15 минут один интервал превысил порог 15 с. В тот момент второй станции для сравнения не было. По сигналу причину установить нельзя.',true)+graph()+
    '<p class="description">Интервал ПЛК измерен между изменениями счётчика в кэше OPC. Шлюз измеряет время запроса и ответа отдельно. Показания относятся к стенду до переноса модема.</p>';
}


function catalog() {
  plot=null;
  return '<div class="row"><p class="description">Комплекты связи подготовлены заранее. Новая станция появится без показаний до проверки её подключения.</p>'+
    '<button data-download>'+icon('save')+'Скачать черновик</button></div>'+
    '<section class="panel table"><table><thead><tr><th>Станция</th><th>ПЛК</th><th>Модем</th><th>Давление</th><th>Состояние</th><th></th></tr></thead><tbody>'+
    rows.map((r,i)=>{
      const s=sample(r);
      return '<tr><td>'+escapeText(r.name)+'<small>'+(kit(r.kit).type==='bench'?'Стенд':'Объект')+' · Комплект '+r.kit+'</small></td>'+
        '<td>'+(s?s.age+' с':'—')+'</td><td>'+(s?.radio!=null?s.radio+' с':'—')+'</td><td>'+(!s||s.stale?'—':s.pressure)+'</td><td>'+state(s)+'</td><td>'+
        '<button data-card="'+i+'">Карточка</button></td></tr>';
    }).join('')+'</tbody></table></section>'+
    notice('В черновике сохраняются только названия и выбранные комплекты. Все станции в макете доступны только для наблюдения.');
}
function render(next) {
  $('#notice').className='';
  view=next;
  $('#notice').textContent='';
  $('#title').textContent={compare:'Сравнение связи', catalog:'Все станции', history:'Запись со стенда',pair:'Два замера'}[view];
  $('#source').innerHTML=view==='history'?'<b class="saved">ЗАПИСЬ</b>15 декабря 2026 · 16:24:10 – 16:39:10 МСК':
    '<b>МАКЕТ</b>Учебные данные · без подключения к оборудованию';
  if (view==='pair') $('#source').innerHTML='<b class="saved">ИЗ ФАЙЛА</b>Сравнение сохранённых измерений';
  $('#total').textContent=rows.length;
  document.querySelectorAll('[data-view]').forEach(el=>el.setAttribute('aria-current',el.dataset.view===view?'page':'false'));
  $('#screen').innerHTML=({compare,catalog,history:historyView,pair:pairView})[view]();
  draw();
}

function describe(pairs) {
  return '<dl class="review">'+pairs.map(([k,v])=>'<div><dt>'+escapeText(k)+'</dt><dd>'+escapeText(v)+'</dd></div>').join('')+'</dl>';
}
function openDialog(title,body) {
  dialog.innerHTML='<div class="dialog-top"><h2 id="dialog-title">'+title+'</h2><button class="bare" data-close aria-label="Закрыть">'+icon('close')+'</button></div>'+body;
  if (!dialog.open) dialog.showModal();
}
function details(i) {
  const r=rows[i], k=kit(r.kit);
  openDialog('Станция',describe([['Название',r.name],['Комплект',r.kit],['Назначение',k.type==='bench'?'Стенд':'Объект'],
    ['Идентификатор',k.id],['Профиль','FATEK · 4 позиции ПЧ'],['Доступ','Только наблюдение']])+
    notice(sample(r)?'Показаны учебные значения. Сведения о подключении к реальному оборудованию отсутствуют.':
      'Первая проверка ещё не выполнена. Для показа значений нужны данные этой станции.')+
    '<div class="actions">'+(!sample(r)?'<button class="bare" id="remove">Убрать из макета</button>':'')+'<button data-close>Закрыть</button></div>');
  if (!sample(r)) $('#remove').onclick=()=>{
    openDialog('Убрать станцию из макета?', '<p class="description">Комплект '+r.kit+' станет доступен для выбора. Это изменение затрагивает только макет.</p>'+
      '<div class="actions"><button data-close>Отмена</button><button id="yes">Убрать станцию</button></div>');
    $('#yes').onclick=()=>{ rows.splice(i,1);pairFile=null;dialog.close(); save('Комплект '+r.kit+' свободен.'); };
  };
}
function addStation(draft={}) {
  const busy=k=>rows.some(r=>r.kit===k.kit);
  const free=kits.filter(k=>!busy(k));
  if (!free.length) {
    openDialog('Свободных комплектов нет',notice('Все комплекты используются. Для следующей станции наладчик должен подготовить отдельное подключение.')+
      '<div class="actions"><button data-close>Закрыть</button></div>');
    return;
  }
  const options='<option value="" disabled>Выберите номер комплекта</option>'+kits.map(k=>'<option value="'+k.kit+'" '+(busy(k)?'disabled':'')+'>Комплект '+k.kit+' · '+
    (k.type==='bench'?'Стенд':'Объект')+(busy(k)?' · уже занят':'')+'</option>').join('');
  openDialog('Добавить станцию','<p class="description">Шаг 1 из 2 · Найдите номер на наклейке модема.</p>'+
    '<form><label>Название станции<input required name="name" maxlength="42" autocomplete="off" placeholder="Например, Северная"></label>'+
    '<label>Комплект связи<select required name="kit">'+options+'</select></label><p class="hint">Маршрут, архив и карта сигналов берутся из шаблона.</p>'+
    '<p id="err" role="alert"></p><div class="actions"><button data-close type="button" class="bare">Отмена</button>'+
    '<button class="primary" type="submit">Проверить выбор'+icon('arrow')+'</button></div></form>');
  const form=dialog.querySelector('form');
  const input=form.elements.namedItem('name'), select=form.elements.namedItem('kit');
  input.value=draft.name||''; select.value=draft.kit||'';
  input.focus();
  form.onsubmit=e=>{
    e.preventDefault();
    const name=normalize(input.value), k=kit(select.value);
    const error=validName(name,rows);
    if (error || !k || busy(k)) {$('#err').textContent=error || 'Выберите свободный комплект.';return;}
    const item={kit:k.kit,name};
    openDialog('Проверить станцию','<p class="description">Шаг 2 из 2 · Проверьте название и номер комплекта.</p>'+
      describe([['Название',name],['Комплект',k.kit+' · '+(k.type==='bench'?'Стенд':'Объект')],['Карта сигналов','FATEK · 4 позиции ПЧ'],
        ['Архив','Отдельный'],['Доступ','Только наблюдение']])+
      notice('В каталоге совпадений нет. Проверка выполнена без связи с оборудованием. Сохранится только черновик.')+
      '<div class="actions"><button id="back">Назад</button><button id="confirm" class="primary">Добавить в макет</button></div>');
    $('#back').onclick=()=>addStation(item);
    $('#confirm').onclick=()=>{
      rows.push(item);
      dialog.close();
      save('Добавлена станция «'+item.name+'». Команды отключены. Черновик можно скачать для проверки наладчиком.');
    };
    $('#back').focus();
  };
}
function download() {
  const blob=new Blob([JSON.stringify({format,inventory,stations:rows},null,2)+'\n'],{type:'application/json'});
  const a=document.createElement('a');
  a.download='stations-draft.json'; a.href=URL.createObjectURL(blob); a.click();
  setTimeout(()=>URL.revokeObjectURL(a.href),1500);
}
document.addEventListener('click',e=>{
  const b=e.target.closest('button'); if (!b) return;
  const d=b.dataset;
  if (d.view) render(d.view);
  if (d.scenario) {scenario=d.scenario; render(view); $('[data-scenario="'+scenario+'"]').focus({preventScroll:true});}
  if (d.metric) {metric=d.metric;render(view);$('[data-metric="'+metric+'"]').focus({preventScroll:true});}
  if (b.id==='add') addStation();
  if ('close' in d) dialog.close();
  if ('download' in d) download();
  if ('import' in d) choosePair();
  if ('card' in d) details(Number(d.card));
});
window.addEventListener('resize',draw);
load();
render('compare');


function readPair(file) {
  if (file.format!=='station-pair-1' || file.inventory!==inventory || !Array.isArray(file.entries) || file.entries.length!==2)
    throw Error('Выберите файл двух замеров для этого каталога.');
  const [a,b]=file.entries;
  if (a.kit===b.kit) throw Error('Один комплект нельзя сравнивать с самим собой.');
  if (a.startMsk!==b.startMsk || !/^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d{1,6})?\+03:00$/.test(a.startMsk) ||
      !Number.isFinite(Date.parse(a.startMsk)) || a.seconds!==900 || b.seconds!==900)
    throw Error('Нужны замеры за одни и те же 15 минут.');
  const finite=n=>Number.isFinite(n) && n>=0 && n<900000;
  for (const item of file.entries) {
    if (!rows.some(r=>r.kit===item.kit)) throw Error('Сначала добавьте обе станции в каталог.');
    const {data}=item;
    for (const key of Object.keys(metrics)) {
      const values=data.series[key];
      if (!Array.isArray(values) || values.length!==60 ||
          values.some(v=>v!==null && (!finite(v) || key==='signal' && v>32))) throw Error('Проверьте значения графика.');
      if (key==='signal') {
        if (data.signal!==null && (!Array.isArray(data.signal) || data.signal.length!==2 ||
            !data.signal.every(n=>Number.isInteger(n) && n>=0 && n<=32))) throw Error('Проверьте уровни сигнала.');
        continue;
      }
      const stat=data[key];
      if (stat===null ? values.some(v=>v!==null) :
          ![stat.n,stat.median,stat.p95,stat.maximum].every(finite) || stat.maximum!==Math.max(...values.filter(v=>v!==null)))
        throw Error('Сводка и показания расходятся.');
    }
    if (!Array.isArray(data.delayed) || data.delayed.some(v=>!Array.isArray(v) || v.length!==2 ||
        !v.every(finite) || v[1]<v[0]) || data.delays!==(data.plc?data.delayed.length:null))
      throw Error('Проверьте интервалы задержек.');
  }
  if (Object.keys(metrics).every(key=>JSON.stringify(a.data.series[key])===JSON.stringify(b.data.series[key])))
    throw Error('Совпадают все ряды. Проверьте источники данных.');
  return file.entries;
}
function choosePair() {
  const input=$('#pair-file');
  input.onchange=async()=>{
    const file=input.files[0]; if (!file) return;
    try {
      if (file.size>100000) throw Error('Файл слишком велик. Нужна сводка двух замеров.');
      pairFile=readPair(JSON.parse(await file.text()));
      render('pair');
    } catch (error) {
      pairFile=null;
      render('pair');
      $('#notice').textContent=error.constructor===Error?error.message:'Не удалось прочитать сводку. Проверьте формат файла.';
      $('#notice').className='error';
    }
  };
  input.click();
}
function pairView() {
  plot=null;
  const open='<input id="pair-file" type="file" accept=".json" hidden><button data-import>'+icon('open')+'Открыть файл замеров</button>';
  const top='<div class="row"><p class="description">'+(pairFile?
    'Начало записи '+escapeText(pairFile[0].startMsk.slice(0,19).replace('T',' '))+' МСК · 15 минут':
    'Откройте подготовленный наладчиком файл с одновременной записью двух станций.')+'</p>'+open+'</div>';
  if (!pairFile) return top+notice('Пока доступны учебные сценарии и архив одного стенда от 15 декабря. Для сравнения нужны два независимых канала, записанных в одно время.');
  plot=pairFile.map(entry=>({name:rows.find(s=>s.kit===entry.kit).name,data:entry.data.series}));
  const label=['Станция','Макс. интервал ПЛК','Интервалы ≥ 15 с','Отклик, медиана','Отклик, p95','Макс. пауза','Сигнал'];
  const cell=(v,suffix='',div=1)=>v==null?'—':number(v/div,3)+suffix;
  const summary=pairFile.map(({data:d},i)=>'<tr><td>'+escapeText(plot[i].name)+'<small>'+cell(d.plc?.n)+' интервалов ПЛК</small></td>'+
    [cell(d.plc?.maximum,' с',1000),cell(d.delays),cell(d.reply?.median,' мс'),cell(d.reply?.p95,' мс'),
      cell(d.wait?.maximum,' с',1000),d.signal?.join('–')||'—'].map(value=>'<td>'+value+'</td>').join('')+'</tr>').join('');
  const [a,b]=pairFile.map(entry=>entry.data);
  const overlap=a.delayed.some(([x,y])=>b.delayed.some(([u,v])=>Math.max(x,u)<Math.min(y,v)));
  const message=!a.plc || !b.plc?'Для сравнения обновлений ПЛК не хватает наблюдений.':
    overlap?'На двух станциях одновременно превышен порог 15 с. Проверьте общие участки связи и ПК.':
    'В завершённых интервалах не видно одновременного превышения 15 с. Пропуски измерений не доказывают устойчивость связи.';
  return top+'<section class="panel table"><table><thead><tr>'+label.map(l=>'<th>'+l+'</th>').join('')+
    '</tr></thead><tbody>'+summary+'</tbody></table></section>'+notice(message,overlap)+graph()+
    '<p class="description">Отклик p95 показывает, за какое время пришли 95 % ответов. Пауза измеряется от ответа до следующего запроса. Прочерк означает, что показаний нет.</p>';
}
