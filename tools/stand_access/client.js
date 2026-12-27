// Same-origin viewer. No command API and no credentials in Web Storage.
const group=new URL(location.href).searchParams.get('group')||'all';
const viewHeaders={'X-Viewer-Group':group};
let generation=0, last=null, pending=null, active=false, visible=false;
const hidden=(id,v)=>{el(id).hidden=v;};
function forget(){
  last=null;visible=false;hide();hidden('intervals',true);
  el('arrival').textContent=el('sourceStep').textContent='';
}
function cancel(){
  generation++;
  pending?.abort();pending=null;
  forget();clearHistory();hidden('history',true);
}
function reveal(show){
  el('password').type=show?'text':'password';
  el('reveal').setAttribute('aria-pressed',String(show));
  el('reveal').setAttribute('aria-label',show?'Скрыть пароль':'Показать пароль');
  el('slash').toggleAttribute('hidden',!show);
}
function gate(message=''){
  cancel();active=false;
  el('station').replaceChildren();hidden('stationBox',true);
  el('password').value='';reveal(false);
  hidden('gate',false);hidden('exit',true);hidden('state',true);
  el('err').textContent=message;hidden('err',!message);
  el('source').textContent='Только просмотр. На чужом телефоне не сохраняйте пароль и выходите после просмотра.';
}
function step(ms){
  return (ms/1000).toFixed(1).replace('.',',')+' с';
}
function seconds(s){const [h,m,t]=s.split(':').map(Number);return 3600*h+60*m+t;}
function elapsed(x){
  return Math.max(0,performance.now()-x.tick,Date.now()-x.wall);
}
function paint(){
  if(!last)return;
  const t=elapsed(last), x=last.frame;
  if(x.age+t>=15000){
    forget();status('Нет свежих данных','Ждём две новые пробы станции.');return;
  }
  if(!visible)return;
  const now=value=>value && value[1]+t<15000?value[0]:null;
  status('Станция на связи','Возраст данных до '+Math.ceil((x.age+t)/1000)+' с',true);
  show({...x,pressure:now(x.pressure),target:now(x.target),hz:x.hz.map(now)},last.rows);
}
function accept(x,tick,wall){
  if(!x || x.age+Math.max(performance.now()-tick,Date.now()-wall)>=15000){
    forget();status('Нет свежих данных','Ждём две новые пробы станции.');return;
  }
  paint();
  if(last?.frame.counter===x.counter)return;
  if(last && ((x.counter-last.frame.counter)&65535)>60)forget();
  const received=performance.now();
  visible=!!last;
  if(last){
    const gap=(seconds(x.time)-seconds(last.frame.time)+86400)%86400;
    el('sourceStep').textContent=gap>0 && gap<=60?gap+' с':'—';
    el('arrival').textContent=step(received-last.received);
    hidden('intervals',false);
  }else status('Получена первая проба','Ждём следующего изменения счётчика.');
  last={frame:x,tick,wall,received,rows:[[x.time,x.counter],...(last?.rows||[])].slice(0,5)};
  paint();
}
async function poll(id){
  if(id!==generation || document.hidden)return;
  const controller=new AbortController();pending=controller;
  const guard=setTimeout(()=>controller.abort(),4500);
  const tick=performance.now(),wall=Date.now();
  try{
    if(!el('station').value){
      const list=await fetch('/stations',{headers:viewHeaders,cache:'no-store',redirect:'error',signal:controller.signal});
      if(id!==generation)return;
      if(list.status===401)return gate(active?'Сеанс завершён. Введите пароль ещё раз.':'');
      if(!list.ok)throw Error();
      const items=await list.json();
      if(id!==generation)return;
      el('station').replaceChildren();
      for(const entry of items)cell(el('station'),'option',entry.title).value=entry.id;
      hidden('stationBox',false);
    }
    const res=await fetch('/current/'+el('station').value,{headers:viewHeaders,cache:'no-store',redirect:'error',signal:controller.signal});
    if(id!==generation)return;
    if(res.status===401)return gate(active?'Сеанс завершён. Введите пароль ещё раз.':'');
    if(!res.ok)throw Error();
    const data=await res.json();
    if(id!==generation)return;
    active=true;hidden('gate',true);hidden('exit',false);hidden('state',false);
    el('source').textContent='Время проб указано по часам офисного ПК. «Приём на телефоне» показывает интервал между обновлениями страницы.';
    accept(data.frame,tick,wall);
    if(el('history').hidden || (historyData && performance.now()-historyData.received>300000))loadHistory();
  }catch{
    if(id!==generation)return;
    forget();hidden('state',false);
    status('Нет связи с сервером','Проверяем подключение заново.');
  }finally{
    clearTimeout(guard);
    if(id===generation)setTimeout(()=>poll(id),1500);
  }
}
function resume(){
  cancel();hidden('state',false);
  status('Подключение','Проверяем доступ к станциям.');
  poll(generation);
}
el('reveal').onclick=()=>reveal(el('password').type==='password');
el('login').onsubmit=async e=>{
  e.preventDefault();
  const btn=el('enter');
  if(btn.disabled)return;
  btn.disabled=true;btn.textContent='Проверяем…';hidden('err',true);
  const body=JSON.stringify({group,password:el('password').value});
  el('password').value='';reveal(false);
  try{
    const r=await fetch('/login',{method:'POST',body,headers:{'Content-Type':'application/json'},
                                 redirect:'error',signal:AbortSignal.timeout(8000)});
    if(r.status===204){active=true;hidden('gate',true);hidden('exit',false);resume();}
    else if(r.status===429)gate('Слишком много попыток. Повторите позже.');
    else gate(r.status===401?'Неверный пароль.':'Не удалось войти. Повторите позже.');
  }catch{gate('Нет связи с сервером. Проверьте подключение.');}
  finally{btn.disabled=false;btn.textContent='Войти';}
};
el('exit').onclick=async()=>{
  cancel();active=false;el('exit').disabled=true;hidden('stationBox',true);
  status('Завершение сеанса','');
  try{
    const res=await fetch('/logout',{method:'POST',redirect:'error',signal:AbortSignal.timeout(5000)});
    if(!res.ok)throw Error();
    gate();
  }catch{
    hidden('exit',false);status('Выход не подтверждён','Восстановите связь и повторите выход.');
  }finally{el('exit').disabled=false;}
};
document.addEventListener('visibilitychange',()=>{
  if(document.hidden){
    cancel();el('password').value='';reveal(false);
    if(active)status('Просмотр приостановлен','');
  }else if(active || el('gate').hidden && el('exit').hidden)resume();
});
window.addEventListener('pagehide',cancel);
window.addEventListener('pageshow',e=>{if(e.persisted)resume();});
window.addEventListener('offline',()=>{
  if(active){cancel();status('Телефон без сети','Показания скрыты.');}
});
window.addEventListener('online',()=>{if(active)resume();});
el('station').onchange=resume;
setInterval(paint,500);
window.addEventListener('DOMContentLoaded',resume,{once:true});
