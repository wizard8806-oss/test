// A private viewer file and a fresh eight-digit selector are both required.
// The signed provisioning channel carries only ephemeral X25519 public keys.
'use strict';
const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const file = path.join(__dirname, 'viewer.key');

function bind(peer, destination=file) {
  if (!/^[A-Za-z0-9_-]{43}$/.test(peer) || Buffer.from(peer,'base64url').toString('base64url')!==peer)
    throw Error('Public key format');
  const publicKey=crypto.createPublicKey({format:'jwk',key:{kty:'OKP',crv:'X25519',x:peer}});
  const pc=crypto.generateKeyPairSync('x25519');
  const secret=crypto.diffieHellman({privateKey:pc.privateKey,publicKey});
  const root=Buffer.from(crypto.hkdfSync('sha256',secret,Buffer.alloc(0),'stand-phone/binding/v2',32));
  secret.fill(0);
  try {
    fs.writeFileSync(destination,root,{flag:'wx',mode:0o600});
    return pc.publicKey.export({format:'jwk'}).x;
  } finally { root.fill(0); }
}

function binding(location=file) {
  const stat=fs.lstatSync(location);
  if (!stat.isFile() || stat.size!==32 || stat.nlink!==1) throw Error('Binding unavailable');
  const root=fs.readFileSync(location);
  if (root.length!==32 || root.equals(Buffer.alloc(32))) throw Error('Binding invalid');
  return root;
}

function pairedSession(root,digits) {
  if (root.length!==32 || !/^[0-9]{8}$/.test(digits)) throw Error('Missing binding or digits');
  const secret=Buffer.from(crypto.hkdfSync('sha256',root,Buffer.from(digits,'ascii'),'stand-phone/pin/v2',32));
  try { return require('./publish.cjs').session(secret); }
  finally { secret.fill(0); }
}

async function start(log, location, transport, line, update) {
  const started=performance.now();
  const root=binding(location);
  try {
    const {send}=require('./publish.cjs');
    line('СТЕНД · 8 ЦИФР · ТОЛЬКО ПРОСМОТР · до 20 минут · остановить Ctrl+C');
    line('Проверяю журнал до минуты. Код появится после первой передачи.');
    if (!await require('./stand.cjs').ready(log,line)) throw Error('Source unavailable');
    let digits=String(crypto.randomInt(100000000)).padStart(8,'0');
    const link=pairedSession(root,digits);
    root.fill(0);
    await send(log,link,transport,update,{
      started,
      onFirstAccepted(){
        line('\nОткройте личный файл Стенда. Введите 8 цифр. Не отправляйте код или фото.');
        line(digits.slice(0,4)+' '+digits.slice(4));
        digits='';
      }
    });
  } finally { root.fill(0); }
}

if (require.main===module) {
  const [, ,mode,arg]=process.argv;
  if (mode==='--bind' && process.argv.length===4) {
    try { console.log('PUBLIC',bind(arg)); }
    catch { console.error('Привязка не создана. Существующий файл не заменяется.');process.exitCode=1; }
  } else if (mode==='--live-20min' && process.argv.length===4 &&
             process.stdout.isTTY && !process.env.NODE_OPTIONS &&
             process.env.NODE_TLS_REJECT_UNAUTHORIZED!=='0') {
    const update=(...args)=>process.stdout.write('\r'+args.join(' ').padEnd(64));
    start(arg,file,fetch,console.log,update).catch(error=>{
      console.error(error.message==='Source unavailable'
        ? '\nНет свежей пробы Стенда. Отправка не начиналась.'
        : '\nПередача остановлена. Проверьте привязку, журнал и доступность сервиса.');
      process.exitCode=1;
    }).finally(()=>console.log('\nСеанс завершён.'));
  } else {
    console.error('Для просмотра нужна отдельная консоль с проверкой TLS и явный запуск сеанса.');
    process.exitCode=1;
  }
}
module.exports={bind,binding,pairedSession,start};
