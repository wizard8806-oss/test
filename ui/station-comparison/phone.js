'use strict';

// Fixed exercises at 14:35 MSK. No clock, subscriptions, device identifiers or commands.
const $ = selector => document.querySelector(selector);
const icon = name => `<svg aria-hidden="true"><use href="#${name}"/></svg>`;
const fmt = n => n == null ? '—' : n.toFixed(1).replace('.', ',');
const now = '14:35:00';
const events = {
  repeat:  ['14:34:47', 'Авария ПЧ 4 · код 9', 'Повторная авария. ПЧ 1–3 на связи.'],
  drive:   ['14:32:18', 'ПЧ 4 не отвечает', 'ПЛК и ПЧ 1–3 отвечают.'],
  plc:     ['14:34:56', 'ПЛК без обновлений', 'Счётчик не менялся 19 с. Модем отвечает.'],
  radio:   ['14:34:52', 'Модем не ответил', 'Тайм-аут служебного канала. Данные ПЛК поступают.'],
  sensor:  ['14:34:57', 'Давление устарело', 'Последней пробе 18 с. Счётчик ПЛК меняется.'],
  back:    ['14:34:28', 'ПЧ 4 снова отвечает', 'Все четыре ПЧ на связи. ПЧ 4 остановлен.'],
  offline: ['14:34:40', 'Сервер недоступен', 'Проверьте интернет и VPN телефона. Состояние станции неизвестно.']
};
const scenarios = {
  repeat:'Повторная авария ПЧ 4',
  drive:'Нет ответа ПЧ 4', plc:'Задержка данных ПЛК', radio:'Нет ответа модема',
  sensor:'Устарело давление', back:'Восстановление ПЧ 4', offline:'Потеря связи с сервером'
};
const explanations = {
  repeat:'Сверьте текущий код на ПЧ 4. В архиве есть предыдущая авария с тем же кодом.',
  drive:'Сначала проверьте обмен с ПЧ 4 по RS‑485 и питание привода. Без ответа нельзя определить код ошибки или подтвердить останов насоса.',
  plc:'Проверьте основной канал опроса от MasterOPC до ПЛК. Ответ модема подтверждает только служебную связь.',
  radio:'Проверьте журнал служебного канала. Одна пропущенная проба не подтверждает обрыв связи со станцией.',
  sensor:'Проверьте время и качество показания, затем источник давления в ПЛК. Свежий счётчик не гарантирует свежесть каждого значения.',
  back:'Проверьте графики за время пропуска. Причина временной потери ответа неизвестна.',
  offline:'Если через VPN недоступны обе станции, проверьте рабочий компьютер и питание сервера. Уведомления с выключенного компьютера не придут.'
};
let site = 'site', exercise = 'drive', page = 'main', metric = 'pressure', minute = 30;
let past = false, second = 1799;
const names = {site:'Ошский', bench:'Стенд'};
const graphTime = i => '14:' + String(5+i).padStart(2,'0');

function snapshot() {
  const bench = site === 'bench';
  const key = bench && exercise !== 'offline' ? 'bench' : exercise;
  if (key === 'offline') return {key, offline:true};
  const age = key === 'plc' ? 19 : bench ? 5 : 3;
  const pressureAge = key === 'sensor' ? 18 : age;
  const fresh = age < 15;
  const radio = key === 'radio' ? null : {
    age:bench ? 6 : 4, csq:bench ? 14 : 22, volts:bench ? 12.1 : 11.9
  };
  const pumps = [1,2,3,4].map(n => {
    const inactive = bench && n > 1;
    const missing = n === 4 && key === 'drive';
    if (inactive) return {n, status:'Не подключён', inactive};
    if (!fresh) return {n, status:'Нет данных', color:'amber'};
    if (missing) return {n, status:'Нет связи', color:'red'};
    if (n===4 && key==='repeat') return {n, status:'Код 9', hz:0, amps:0, fault:9, color:'red'};
    const hz = bench ? 0 : [48,42,0,0][n-1];
    return {n, hz, amps:bench ? 0 : [18,16,0,0][n-1],
            status:hz ? 'Работа' : n === 3 ? 'Резерв' : 'Остановлен',
            color:hz ? 'green' : ''};
  });
  return {key, bench, pumps, age, radio, fresh, pressureAge,
    pressure: !bench && fresh && pressureAge < 15 ? (key === 'back' ? 4.2 : 3.8) : null,
    setpoint: fresh ? 4.3 : null, mode:!fresh ? 'Нет данных' : bench ? 'Стоп' : 'Авто'};
}

function color(key) {
  if (key === 'back' || key === 'bench') return 'green';
  return key === 'drive' || key === 'repeat' ? 'red' : 'amber';
}

function banner(s) {
  const [time, title, text] = events[s.key] || [now, 'Стенд в режиме «Стоп»', 'Подключён один ПЧ без двигателя.'];
  const tone = color(s.key);
  return `<button class="banner ${tone}" data-action="reason">
    ${icon(tone === 'green' ? 'ok' : 'warn')}
    <span><strong>${title}</strong><span>${text}</span></span>
    <time>${time}</time>${icon('right')}</button>`;
}

function details(rows) {
  return '<dl>' + rows.map(([k,v]) => `<div><dt>${k}</dt><dd>${v}</dd></div>`).join('') + '</dl>';
}

function connections(s) {
  const radio = s.radio;
  return `<button class="channels" data-view="link">
    <span class="${s.fresh?'green':'amber'}">${icon('overview')}ПЛК · ${s.age} с</span>
    <span class="${radio?'green':'amber'}">${icon('network')}${radio ? '4G · сигнал '+radio.csq : 'Модем · нет ответа'}</span>
    ${radio ? '<span>'+fmt(radio.volts)+' В</span>' : ''}${icon('right')}</button>`;
}

function overview(s) {
  const pressure = s.pressure == null
    ? `<span class="missing">${s.bench?'Нет датчика':'Нет свежих данных'}</span>`
    : `<strong>${fmt(s.pressure)}</strong> бар`;
  return `${banner(s)}<div class="overview"><section>
    <div class="metrics">
      <div><h2>Давление</h2><div id="pv">${pressure}</div></div>
      <div><h2>Уставка</h2><div id="sp">${s.setpoint == null ? '—' : fmt(s.setpoint)+' бар'}</div></div>
      <div><h2>Режим</h2><div>${s.mode}</div></div>
    </div>
    ${s.bench ? '' : `<button class="history" data-metric="pressure">
      <span class="row"><span>Давление за 30 мин</span>${icon('trend')}</span>
      ${chart(s, 'pressure', null)}</button>`}
    ${connections(s)}
  </section>
  <section class="pumps"><div class="pump header"><h2>Насосы</h2><span>Гц</span><span>А</span></div>
    ${s.pumps.map(p => `<button class="pump" data-pump="${p.n}">
       <span class="pumpName ${p.color||''}">${icon('pump')}<b>№${p.n}</b>${p.status}</span>
       <span>${fmt(p.hz)}</span><span>${fmt(p.amps)}</span>${icon('right')}</button>`).join('')}
  </section></div>`;
}

function links(s) {
  const r = s.radio;
  return `<section><h2>Телефон и сервер</h2>${details([['Обновление экрана',now+' МСК']])}
    <h2>ПЛК · основной канал</h2>${details([
      ['Счётчик ПЛК',s.fresh?'Меняется':'Нет обновлений'],
      ['Последнее изменение',s.age+' с назад'],
      ['Давление',s.bench?'Нет датчика':s.pressure == null ? 'Устарело' : fmt(s.pressure)+' бар'],
      ...(!s.bench ? [['Возраст давления',s.pressureAge+' с']] : []),
      ['Ответы ПЧ',!s.fresh?'Нет данных':s.bench?'1 из 1':s.key==='drive'?'3 из 4':'4 из 4']
    ])}
    <h2>Модем · служебный канал</h2>${details([
      ['Опрос',r ? r.age+' с назад' : 'Нет ответа'],
      ['Сеть',r?'4G':'—'],
      ['Уровень сигнала',r ? r.csq+' CSQ':'—'],
      ['Питание',r ? fmt(r.volts)+' В':'—']
    ])}
    <p class="note">CSQ — оценка уровня сигнала модема. Одно значение не объясняет задержку обмена.</p>
    ${s.key==='bench'?'':`<p>${explanations[s.key]}</p>`}</section>`;
}

function timeline(s) {
  if (s.key === 'bench') return '<p>В этом примере стенда нет зарегистрированных событий.</p>';
  if (s.key === 'repeat') return `<h2 class="kicker">Сейчас · 20 декабря</h2>
    <div class="alarmNow">
      <div class="row"><strong>ПЧ 4 · код 9</strong><time>14:34:47</time></div>
      <p>Авария активна · 13 с</p>
      <button class="action" data-metric="hz4">Последние 30 минут${icon('right')}</button>
    </div>
    <h2 class="kicker">Завершённые · 20 декабря</h2>
    <article class="episode"><div class="row"><strong>ПЧ 4 · код 9</strong><time>14:16:00</time></div>
      <p>Завершена в 14:16:13 · 13 с</p>
      <span>Нет данных о квитировании</span>
      <button class="action" data-metric="hz4" data-past="1">График этой аварии${icon('right')}</button>
    </article>`;
  const keys = s.key === 'back' ? ['back','drive'] : [s.key];
  return `<h2>${keys.length>1?'Связь восстановлена':'Активное событие'}</h2>
    ${keys.map(key => `<article class="${color(key)}">
      ${icon(key==='back'?'ok':'warn')}<div><time>${events[key][0]} МСК</time>
      <h3>${events[key][1]}</h3><p>${events[key][2]}</p>
      ${key==='drive' ? '<button class="action" data-metric="hz4">Частота ПЧ 4 за 30 мин'+icon('right')+'</button>':''}</div>
    </article>`).join('')}
    <p class="note">${explanations[s.key]}</p>`;
}

// One synthetic sample per minute from 14:05 to 14:35. Null breaks a line.
function series(s, id) {
  if (s.key==='repeat') return Array.from({length:31}, (_,i)=>incidentValue(id,300+i*60));
  const pressure = id === 'pressure';
  const n = Number(id.slice(-1));
  const pump = !pressure && s.pumps[n-1];
  if (s.bench && (pressure || pump.inactive)) return [];
  return Array.from({length:31}, (_,i) => {
    if (i===30) return pressure ? s.pressure : (pump.hz ?? null);
    if (s.bench) return 0;
    if (!pressure) {
      if (n===4 && ['drive','back'].includes(s.key)) return i<28 ? 35 : null;
      return [48,42,0,0][n-1];
    }
    if (i>27) return s.key==='back' ? [3.8,4.0][i-28] : [3.9,3.8][i-28];
    return [4.1,4.2,4.2,4.1,4.1,4.2,4.3,4.3,4.2,4.1,4.2,4.2,4.3,4.3,
            4.2,4.2,4.1,4.1,4.2,4.3,4.2,4.2,4.1,4.2,4.2,4.3,4.2,4.1][i];
  });
}

function hasDriveEvent(s,id) {
  return (id==='pressure' || id==='hz4') && ['back','drive'].includes(s.key);
}

function chart(s, id, cursor) {
  const values = series(s,id);
  if (!values.length) return '<p class="note">Для этого канала нет архива.</p>';
  const small = cursor == null, height = small ? 64 : 152;
  const pressure = id==='pressure', lo=pressure ? 3.6 : 0, hi=pressure ? 4.5 : 50;
  const x = i => 7+i*10;
  const y = value => 7+(height-14)*(hi-value)/(hi-lo);
  let path = '';
  values.forEach((v,i) => {
    if (v!=null) path += (values[i-1]==null ? 'M' : 'L') + x(i)+' '+y(v)+' ';
  });
  const pos = cursor ?? 30, v = values[pos];
  const target = pressure && s.setpoint!=null;
  const eventX = x(27 + 18/60); // 14:32:18 between minute samples
  const showLoss = !small && hasDriveEvent(s,id);
  const at = value => `<path d="M7 ${y(value)}H307"/>`;
  return `<svg class="plot" viewBox="0 0 314 ${height}" role="img" aria-label="${pressure?'Давление':'Частота ПЧ '+id.slice(-1)} с 14:05 до 14:35">
    <g class="grid">${at(lo)}${at((hi+lo)/2)}${at(hi)}
    ${[0,10,20,30].map(i=>`<path d="M${x(i)} 7V${height-7}"/>`).join('')}</g>
    ${target?`<g class="target">${at(s.setpoint)}</g>`:''}
    ${showLoss?`<path class="lost" d="M${eventX} 4V${height-4}"/>`:''}
    <path class="curve" d="${path}"/>
    ${small?'':`<path class="cursor" d="M${x(pos)} 1V${height-1}"/>`}
    ${values.map((a,i)=>a!=null && (i===pos || (values[i-1]==null && values[i+1]==null))
     ? `<circle cx="${x(i)}" cy="${y(a)}" r="4"/>`:'').join('')}
    </svg><span class="axis">${[0,10,20,30].map(i=>' <span>'+graphTime(i)+'</span>').join('')}</span>`;
}

function readout(s) {
  const value = series(s,metric)[minute];
  return `<div class="reading"><time>${graphTime(minute)} МСК</time><strong class="${value==null ? 'amber' : ''}">${value==null ? 'Нет данных' : fmt(value)+(metric==='pressure'?' бар':' Гц')}</strong></div>
    ${chart(s,metric,minute)}`;
}

// Offline fixture. Time is seconds from 14:00 MSK, sampled at 1 Hz.
// The previous and current faults share code 9, but have different start times.
const clock = t => '14:' + [Math.floor(t/60), t%60].map(n=>String(n).padStart(2,'0')).join(':');
const channels = [
  ['pressure','Давление','бар',3,5], ['accepted','Уставка','бар',3,5],
  ...[1,2,3,4].flatMap(n=>[
    ['hz'+n,'Частота ПЧ '+n,'Гц',0,50], ['amps'+n,'Ток ПЧ '+n,'А',0,20]
  ])
];
function incidentValue(id,t) {
  if (id==='accepted') return 4.3;
  const running = t<960 || (t>=1110 && t<2087);
  const hz = running ? 35 + 3*Math.sin(t/83) + 1.2*Math.sin(t/27) : 0;
  if (id==='pressure') return (running ? 4.2 : 3.87) + .08*Math.sin(t/50);
  const n = Number(id.slice(-1));
  if (n===4 && t>=855 && t<870) return null;
  return (id.startsWith('hz') ? [48,42,0,hz] : [18,16,0,hz*.31])[n-1];
}

const windowStart = () => past ? 60 : 300;
const traceX = i => 33 + 270*i/1800;
function incidentTrends() {
  const [,label,unit,lo,hi] = channels.find(c=>c[0]===metric);
  const from = windowStart();
  const event = past ? 960 : 2087;
  const x = traceX;
  const y = v => 134 - (v-lo)*119/(hi-lo);
  const mark = x(event-from);
  const hasLoss = metric==='hz4' || metric==='amps4';
  let path = '', previousValid = false;
  for (let i=0;i<1800;i++) {
    const v = incidentValue(metric,from+i);
    if (v!=null) path += (previousValid?'L':'M') + x(i).toFixed(2)+' '+y(v).toFixed(2);
    previousValid = v!=null;
  }
  const ticks = [lo,(lo+hi)/2,hi].map(v=>
    `<path d="M33 ${y(v)}H303"/><text x="26" y="${y(v)+4}">${v}</text>`).join('');
  const times = [0,600,1200,1800].map((i,n)=>
    `<path d="M${x(i)} 15V134"/><text x="${x(i)}" y="154" text-anchor="${n===0?'start':n===3?'end':'middle'}">${clock(from+i).slice(0,5)}</text>`).join('');
  return `<button class="liveAlert" data-view="log">${icon('warn')}Сейчас · ПЧ 4 · код 9 <time>14:34:47</time>${icon('right')}</button>
    <div class="period row"><div><strong>${past?'Выбранная авария':'Последние 30 минут'}</strong>
    <div>${past?'20 дек · 14:16:00–14:16:13':'20 дек · до 14:35:00'} МСК</div></div>
    <button class="action" data-metric="${metric}" ${past?'':'data-past="1"'}>${past?'К текущим':'К аварии'}</button></div>
    <section class="trace">
      <label class="choose">Показатель<select id="metric">
        ${channels.map(([id,name])=>`<option value="${id}" ${metric===id?'selected':''}>${name}</option>`).join('')}
      </select></label>
      <div id="reading" class="reading" aria-live="polite"></div>
      <svg class="plot timing" viewBox="0 0 314 165" role="img"
         aria-label="${label}, ${unit}, ${clock(from)}–${clock(from+1800)} МСК">
        <g class="grid">${ticks}${times}</g>
        ${hasLoss ? `<rect class="blank" x="${x(855-from)}" width="${x(870-from)-x(855-from)}" y="15" height="119"/>` : ''}
        <path class="lost" d="M${mark} 8V134"/>
        <path class="curve" d="${path}"/>
        <path class="cursor" id="cursorLine"/><circle id="cursorDot" r="4"/>
      </svg>
      <div class="scrub">
        <button data-step="-1" aria-label="Секундой раньше">−</button>
        <input type="range" min="0" max="1799" value="${second}" id="seconds" aria-label="Секунда графика">
        <button data-step="1" aria-label="Секундой позже">+</button>
      </div>
      <div class="legend"><span class="loss">${clock(event)} · код 9</span>
        ${hasLoss?'<span class="gapKey">15 с без данных</span>':''}</div>
    </section>
    <div class="row probeLinks"><button data-view="log" class="action">События</button>
    ${hasLoss?'<button class="action" data-seek="855">Показать пропуск</button>':''}
    <button class="action" data-seek="${event}">К началу аварии</button></div>`;
}

function moveCursor(offset) {
  const from = windowStart();
  second = Math.max(0,Math.min(1799,offset));
  const t = from + second, value = incidentValue(metric,t);
  const [, ,unit,lo,hi] = channels.find(c=>c[0]===metric);
  const x = traceX(second);
  $('#seconds').value = second;
  $('#seconds').setAttribute('aria-valuetext',clock(t));
  $('#reading').innerHTML = `<time>${clock(t)} МСК</time><strong class="${value==null?'amber':''}">${value==null?'Нет данных':fmt(value)+' '+unit}</strong>`;
  $('#cursorLine').setAttribute('d',`M${x} 10V134`);
  $('#cursorDot').style.display = value==null?'none':'';
  if (value!=null) {
    $('#cursorDot').setAttribute('cx',x);
    $('#cursorDot').setAttribute('cy',134-(value-lo)*119/(hi-lo));
  }
}

function trends(s) {
  if (s.key==='repeat') return incidentTrends();
  const channels = [['pressure','Давление'], ...s.pumps.map(p=>['hz'+p.n,'Частота ПЧ '+p.n])];
  const samples = series(s,metric);
  return `<label class="choose">Показатель<select id="metric">
    ${channels.map(([id,label])=>`<option value="${id}" ${metric===id?'selected':''}>${label}</option>`).join('')}
    </select></label>
    <div id="readout" aria-live="polite">${readout(s)}</div>
    ${samples.length ? `<input type="range" id="minute" min="0" max="30" value="${minute}" aria-label="Минута графика" aria-valuetext="${graphTime(minute)}">
      ${hasDriveEvent(s,metric) ? '<p class="loss">14:32:18 · пропал ответ ПЧ 4</p>':''}
      <p class="note">Ползунок показывает значение за выбранную минуту.</p>
      ${metric==='pressure' && s.setpoint!=null ? '<p class="ref">Уставка '+fmt(s.setpoint)+' бар</p>':''}
      ${samples.includes(null) ? '<p class="amber">Пропуск на графике означает отсутствие достоверных показаний.</p>' : ''}
      <p>${metric==='pressure'?'Шкала от 3,6 до 4,5 бар':'Шкала от 0 до 50 Гц'} · шаг 1 мин</p>`:''}`;
}

function show(title, body) {
  $('#sheetTitle').textContent = title;
  $('#sheet').innerHTML = body;
  $('dialog').showModal();
}

function pumpInfo(s,n) {
  const p = s.pumps[n-1];
  const missing = p.hz == null;
  const note = p.inactive ? 'На стенде подключён только ПЧ 1.' : !s.fresh ? explanations.plc :
    missing ? explanations.drive : s.bench ? 'На стенде нет двигателя.' : 'Частота и ток показаны по данным ПЧ.';
  show('Насос №'+n, `<h3 class="${p.color||''}">${p.status}</h3>${details([
    ['Частота',missing ? '—' : fmt(p.hz)+' Гц'],['Ток',missing ? '—' : fmt(p.amps)+' А'],
    ['Код ошибки ПЧ',missing ? 'Нет данных' : String(p.fault || 0)]
  ])}<p>${note}</p>
  ${s.key==='drive' && n===4 ? '<p class="note">Архив за 14:32 МСК · 35,0 Гц, 12,0 А</p>':''}
  ${p.inactive?'':`<button class="action" data-metric="hz${n}">Частота ПЧ ${n} за 30 мин${icon('right')}</button>`}`);
}

function render() {
  const s = snapshot();
  const label = $('nav [data-view="'+page+'"]').textContent.trim();
  document.title = names[site]+' · '+label+' · Учебные данные';
  $('#stationName').textContent = names[site];
  $('#station').value = site;
  for (const b of document.querySelectorAll('nav button')) {
    if (b.dataset.view === page) b.setAttribute('aria-current','page');
    else b.removeAttribute('aria-current');
  }
  const title = `<h1 id="title" class="${page==='main' || (s.key==='repeat' && page==='plot')?'sr':''}">${label}</h1>`;
  const content = s.offline ? banner(s)+'<p>'+explanations.offline+'</p>' :
    ({main:overview,link:links,log:timeline,plot:trends})[page](s);
  $('#view').innerHTML = title + content;
  if ($('#seconds')) moveCursor(second);
}

function navigate(to) {
  $('dialog').close();
  page = to;
  render();
  window.scrollTo(0,0);
  $('#view').focus({preventScroll:true});
}

$('#station').addEventListener('change', e=>{
  site = e.target.value;
  past = false;
  second = 1799;
  metric = 'pressure';
  minute = 30;
  navigate('main');
});
$('#examples').onclick = () => {
  show('Учебные сценарии', `<p>Снимок на 14:35 МСК. Значения вымышлены. Связи с оборудованием нет.</p>
    ${Object.entries(scenarios).map(([id,text])=>
      `<button class="example" data-example="${id}" aria-pressed="${id===exercise}">${text}${icon(id===exercise?'ok':'right')}</button>`).join('')}
    <p class="note">Примеры относятся к Ошскому. Потеря доступа к серверу затрагивает обе станции.</p>`);
};
$('#dismiss').onclick = () => $('dialog').close();
document.addEventListener('click', e=>{
  const button = e.target.closest('button');
  if (!button) return;
  const d = button.dataset;
  if (d.example) {
    site = 'site';
    exercise = d.example;
    past = false;
    second = 1799;
    metric = exercise==='repeat' ? 'hz4' : 'pressure';
    minute = 30;
    navigate('main');
  } else if (d.view) navigate(d.view);
  else if (d.metric) {
    metric = d.metric; minute = 30;
    past = d.past === '1';
    second = past ? 900 : 1799;
    navigate('plot');
  }
  else if (d.step) moveCursor(second + Number(d.step));
  else if (d.seek) moveCursor(Number(d.seek) - windowStart());
  else if (d.pump) pumpInfo(snapshot(),Number(d.pump));
  else if (d.action==='reason') {
    const s = snapshot();
    show(events[s.key]?.[1] || 'Стенд', `<p>${explanations[s.key] || 'На стенде доступен только ПЧ 1 без двигателя. Остальные три привода не подключены.'}</p>
      ${s.key==='repeat'?`<button class="action" data-view="log">События ПЧ 4${icon('right')}</button>`:''}
      ${s.offline?'':`<button class="action" data-view="link">Диагностика связи${icon('right')}</button>`}`);
  }
});
$('#view').addEventListener('change', e=>{
  if (e.target.id !== 'metric') return;
  metric = e.target.value;
  minute = 30;
  render();
  $('#metric').focus({preventScroll:true});
});
$('#view').addEventListener('input', e=>{
  if (e.target.id==='seconds') return moveCursor(Number(e.target.value));
  if (e.target.id !== 'minute') return;
  minute = Number(e.target.value);
  e.target.setAttribute('aria-valuetext',graphTime(minute));
  $('#readout').innerHTML = readout(snapshot());
});
render();
