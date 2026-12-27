// Optional offline exercise of the same two sample streams and visible station page.
{
 const button=$('check'),result=$('result'),step=$('step'),scenario=$('scenario');
 const nav=document.querySelector('nav'),main=document.querySelector('main');
 scenario.disabled=true;
 step.textContent='За 6 секунд проверим обновление, обрыв и возврат показаний. Всё происходит на телефоне.';
 button.disabled=false;
 button.onclick=()=>{
  scenario.disabled=button.disabled=true;
  scenario.value='OK';
  openPage(0);
  nav.hidden=main.inert=true;
  button.textContent='Идёт проверка…';
  result.className='';
  result.textContent='1 из 3 · Обновление';
  step.textContent='Ждём две новые пробы с давлением.';
  const start=performance.now();
  let previous=gate.frame,first=null,lostAt=null,waiting=false;
  function end(passed){
   clearInterval(timer);
   scenario.value='OK';
   nav.hidden=main.inert=scenario.disabled=button.disabled=false;
   button.textContent='Повторить';
   result.className=passed?'good':'bad';
   result.textContent=passed?'Тест пройден':'Тест прерван';
   step.textContent=passed?'Давление обновилось, исчезло при обрыве и вернулось после двух свежих проб.':
    'Оставьте страницу открытой и повторите проверку.';
  }
  const timer=setInterval(()=>{
   if(!active||performance.now()-start>12000)return end(false);
   if(scenario.value==='plc'){
    if(lostAt===null){
     if(!live.hidden)return;
     if(live.childElementCount||!warning.textContent.includes('Нет свежих данных ПЛК')||
        !$('radio').textContent.includes('4G'))return end(false);
     lostAt=modem.watermark;
     step.textContent='Давление скрыто. Показания модема остались.';
    }else if(modem.watermark>lostAt){
     scenario.value='OK';
     result.textContent='3 из 3 · Возврат данных';
     step.textContent='Ожидаем новые показания.';
    }
    return;
   }
   if(!gate.frame||previous===gate.frame)return;
   previous=gate.frame;
   const visible=!live.hidden&&live.querySelector('.metrics strong')?.textContent===
     gate.frame[4].replace('.',',')+' бар';
   if(lostAt!==null){
    if(waiting)return end(visible);
    if(!live.hidden||live.childElementCount||!warning.textContent.includes('Ждём вторую пробу'))return end(false);
    waiting=true;
    step.textContent='Первая проба получена. Ждём вторую.';
   }else if(first===null)first=gate.time;
   else if(visible&&gate.time>first){
    result.textContent='2 из 3 · Пробный обрыв';
    step.textContent='Прерываем только учебный поток ПЛК.';
    scenario.value='plc';
   }
  },100);
 };
}
