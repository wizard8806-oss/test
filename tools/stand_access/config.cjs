'use strict';
const fs=require('node:fs');
const isID=name=>/^[a-z][a-z0-9_-]{0,31}$/.test(name);
function load(){
  if(process.env.STAND_ACCESS_FILE)return fs.readFileSync(process.env.STAND_ACCESS_FILE,'utf8');
  return process.env.STAND_ACCESS;
}
function parse(raw){
  const {groups,stations}=JSON.parse(raw);
  function bytes(s,n){
    if(typeof s!=='string')throw Error('Missing configuration');
    const b=Buffer.from(s,'base64url');
    if(b.length!==n || b.toString('base64url')!==s)throw Error('Invalid configuration');
    return b;
  }
  const devices=new Map(),users=new Map();
  for(const [id,row] of Object.entries(stations)){
    if(!isID(id)||typeof row.title!=='string'||!row.title.trim()||row.title.length>72)throw Error('Station');
    const key=bytes(row.writer,32).toString('hex');
    if([...devices.values()].some(s=>s.key===key))throw Error('Duplicate sender');
    devices.set(id,{title:row.title,key});
  }
  for(const [id,row] of Object.entries(groups)){
    if(id==='all' && row.stations==='*')row.stations=[...devices.keys()];
    if(!isID(id)||!Array.isArray(row.stations)||!row.stations.length||
       !row.stations.every(s=>devices.has(s)))throw Error('Scope');
    users.set(id,{salt:bytes(row.salt,16),viewer:bytes(row.viewer,32),stations:row.stations});
  }
  if(!users.size)throw Error('Missing viewer configuration');
  return {devices,users};
}
module.exports={load,parse};
