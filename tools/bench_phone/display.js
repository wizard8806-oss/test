'use strict';
const el = id => document.getElementById(id);
function status(title,detail,active=false) {
  el('title').textContent=title;
  el('detail').textContent=detail;
  el('state').classList.toggle('on',active);
}
function cell(parent,tag,text,cls='') {
  const node=document.createElement(tag);
  node.className=cls; node.textContent=text; parent.append(node);
  return node;
}
function hide() {
  el('data').hidden=true;
  for(const id of ['count','moment','pressure','target','pumps','quality','rows'])el(id).replaceChildren();
}
function show(p,entries) {
  el('count').textContent=String(p.counter);
  el('moment').textContent=p.time;
  for(const name of ['pressure','target']){
    const field=el(name),v=p[name];
    field.classList.toggle('na',v==null);
    field.textContent=v==null?'Нет данных':(v/100).toFixed(2).replace('.',',');
    if(v!=null)cell(field,'span',' бар','unit');
  }
  el('pumps').replaceChildren();
  p.hz.forEach((v,i)=>{
    const row=cell(el('pumps'),'div','','pump');
    cell(row,'span','ПЧ '+(i+1));
    cell(row,'span',v==null?'Нет данных':(v/10).toFixed(1).replace('.',',')+' Гц',v==null?'na':'');
  });
  el('quality').textContent=p.hz.includes(null)?'При отсутствии подтверждения нельзя судить об остановке насоса.':'';
  el('rows').replaceChildren();
  for(const [time,n] of entries){
    const row=cell(el('rows'),'tr','');
    cell(row,'td',time); cell(row,'td',String(n));
  }
  el('data').hidden=false;
}
