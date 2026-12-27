// Receive only. No channel back to the office and no local storage.
import {gcm} from '@noble/ciphers/aes.js';
import {hkdf} from '@noble/hashes/hkdf.js';
import {sha256} from '@noble/hashes/sha2.js';
import {bytesToHex, hexToBytes} from '@noble/hashes/utils.js';

const aad = new TextEncoder().encode('stand-phone/v1');
const ttl=15000;
let link, stream, high=0, last, ticks=[], valid=false, deadline=0, timer;
const int=(v,cap=65535)=>Number.isSafeInteger(v) && v>=0 && v<=cap;
const field=x=>x===null || (Array.isArray(x) && x.length===2 && int(x[0]) && int(x[1],ttl-1));
function checked(x) {
  return x && x.v===1 && x.source==='stand' && int(x.counter) && int(x.age,ttl-1) &&
    /^([01]\d|2[0-3]):[0-5]\d:[0-5]\d$/.test(x.time) &&
    Array.isArray(x.hz) && x.hz.length===4 && [x.pressure,x.target,...x.hz].every(field) &&
    (!x.pressure || x.pressure[0]<=1600) &&
    (!x.target || (x.target[0]>=10 && x.target[0]<=1190 && x.target[0]%10===0)) &&
    x.hz.every(h=>!h||h[0]<=5990);
}
function reset(title,detail) {
  last=null;ticks=[];valid=false;
  hide(); status(title,detail);
}
function ageOf(packet) {
  return Math.max(0,Date.now()-packet.sent,performance.now()-packet.received+packet.delay);
}
function paint() {
  if(!last)return;
  const delay=ageOf(last), x=last.frame;
  if(delay+x.age>=ttl){
    reset('Нет свежих данных','Ждём две новые пробы стенда.');
    return;
  }
  if(!valid)return;
  const current=v=>v && delay+v[1]<ttl?v[0]:null;
  status('Стенд на связи','Проба не старше '+Math.ceil((delay+x.age)/1000)+' с · Только чтение',true);
  show({...x,pressure:current(x.pressure),target:current(x.target),hz:x.hz.map(current)},ticks);
}
function receive(event) {
  if (!link || document.hidden || event.data.length>3500)return;
  let packet;
  try {
    const envelope=JSON.parse(event.data);
    if(envelope.topic!==link.topic || envelope.event!=='message' ||
       typeof envelope.message!=='string' || envelope.message.length!==720)return;
    const bytes=Uint8Array.from(atob(envelope.message), c=>c.charCodeAt(0));
    if(bytes.length!==540)return;
    const clear=gcm(link.key,bytes.subarray(0,12),aad).decrypt(bytes.subarray(12));
    packet=JSON.parse(new TextDecoder().decode(clear));
  } catch {return;}
  if(!packet || packet.v!==1 || !int(packet.seq,200) || packet.seq<=high ||
     !Number.isSafeInteger(packet.sent))return;
  high=packet.seq;
  const delay=Date.now()-packet.sent;
  if(delay< -2500 || delay>=ttl)
    return reset('Время пробы не подтверждено','Проверьте автоматическую настройку времени телефона.');
  if(!checked(packet.frame) || packet.frame.age+delay>=ttl)
    return reset('Нет свежих данных','Офисный ПК не подтвердил показания стенда.');
  const current=packet.frame;
  const delta=last && ((current.counter-last.frame.counter)&65535);
  if(last && (ageOf(last)+last.frame.age>=ttl || packet.sent<=last.sent || !delta || delta>60))
    reset('Обновление прервалось','Ждём следующую пробу.');
  valid=!!last;
  last={...packet,received:performance.now(),delay:Math.max(0,delay)};
  ticks.unshift([current.time,current.counter]);ticks=ticks.slice(0,5);
  if(!valid)status('Получена первая проба','Ждём изменения счётчика ПЛК.');
  paint();
}
function closeStream() {
  clearTimeout(timer);
  stream?.close();stream=null;
}
function subscribe(){
  closeStream();
  if(!link || document.hidden)return;
  reset('Подключение','Ожидаем сообщения от офисного ПК.');
  const source=new EventSource('https://ntfy.sh/'+link.topic+'/sse');
  stream=source;
  source.onmessage=e=>{if(stream===source)receive(e)};
  source.onerror=()=>{
    if(stream===source)reset('Нет связи с сервисом','Проверьте подключение телефона к интернету.');
  };
  timer=setTimeout(()=>{
    if(stream===source && !last)status('Нет данных стенда','Проверьте код и убедитесь, что сеанс на ПК ещё открыт.');
  },24000);
}
function leave(){
  closeStream();
  link?.key.fill(0);link=null;high=0;deadline=0;
  el('pair').hidden=false;el('leave').hidden=true;
  el('key').value='';el('key').type='password';el('visible').checked=false;
  reset('Просмотр отключён','Для сеанса нужны интернет на обоих устройствах и код с ПК.');
}
el('visible').onchange=()=>{el('key').type=el('visible').checked?'text':'password'};
el('connect').onclick=()=>{
  let raw;
  if (__PERSONAL__) {
    const digits=el('key').value.replace(/\s/g,'');
    if(!/^[0-9]{8}$/.test(digits)){
      status('Проверьте код','Нужны ровно 8 цифр из окна на ПК.');
      return;
    }
    const root=hexToBytes('__PERSONAL_ROOT__');
    const encode=new TextEncoder();
    raw=hkdf(sha256,root,encode.encode(digits),encode.encode('stand-phone/pin/v2'),32);
    root.fill(0);
  } else {
    const code=el('key').value.replace(/[\s-]/g,'');
    if(!/^[a-fA-F0-9]{32}$/.test(code)){
      status('Проверьте код','Нужны 32 символа. Допустимы цифры и латинские буквы A–F.');
      return;
    }
    raw=hexToBytes(code);
  }
  const material=hkdf(sha256,raw,new Uint8Array(),aad,48);
  raw.fill(0);
  link={topic:bytesToHex(material.subarray(0,16)),key:material.subarray(16)};
  deadline=performance.now()+20*60*1000;
  el('key').value='';el('pair').hidden=true;el('leave').hidden=false;
  subscribe();
};
if (__PERSONAL__) {
  el('key').onkeydown=e=>{
    if(e.key==='Enter'){
      e.preventDefault();
      el('connect').click();
    }
  };
}
el('leave').onclick=leave;
document.addEventListener('visibilitychange',()=>{
  if(document.hidden){
    closeStream(); reset('Просмотр приостановлен','');
  }else if(link)subscribe();
});
window.addEventListener('pagehide',leave);
window.addEventListener('online',()=>{if(link)subscribe()});
window.addEventListener('offline',()=>{if(link){closeStream();reset('Телефон без сети','Данные скрыты.')}});
setInterval(()=>{
  if(!link)return;
  if(performance.now()>=deadline){leave();status('Сеанс завершён','Срок просмотра истёк.');}
  else paint();
},500);
el('source').textContent=__PERSONAL__
  ? 'Личный файл. Не пересылайте его и код другим людям. Показания Стенда передаются через ntfy.sh в зашифрованном виде.'
  : 'Показания стенда из журнала MasterOPC. Код хранится в памяти страницы. Передача через ntfy.sh зашифрована.';
leave();
