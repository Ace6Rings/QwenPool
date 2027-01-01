// SPDX-License-Identifier: AGPL-3.0-only
// Author/Maintainer: Ace6Rings (AI-assisted development)
'use strict';
const $=id=>document.getElementById(id);
let messages=[],busy=false,epoch=0,issuedId=null;
const inflight=new Set();
const key=()=> $('key').value.trim();
const current=e=>e===epoch;
function status(s){$('status').textContent=s}
function chat(role,text){const a=document.createElement('article');a.className=role;a.textContent=text;$('conversation').appendChild(a);$('conversation').scrollTop=$('conversation').scrollHeight;}
function controls(){
 const selected=$('model').selectedOptions[0];
 $('send').disabled=busy||!key()||!selected||selected.disabled;
 $('issue').disabled=busy;$('models').disabled=busy||!key();$('model').disabled=busy;$('scope').disabled=busy;
}
function reset(clearKey=true){
 epoch++;for(const c of inflight)c.abort();inflight.clear();busy=false;messages=[];issuedId=null;
 if(clearKey)$('key').value='';
 $('prompt').value='';$('conversation').replaceChildren();$('keys').replaceChildren();
 $('keyInfo').textContent='';$('model').replaceChildren(new Option('Auto — available worker','qwenpool/auto'));
 controls();
}
async function request(path,body,bearer,e=epoch){
 const controller=new AbortController();inflight.add(controller);
 try{
  const headers={};if(body!==undefined)headers['Content-Type']='application/json';
  if(bearer)headers.Authorization='Bearer '+bearer;
  const r=await fetch(path,{method:body===undefined?'GET':'POST',headers,body:body===undefined?undefined:JSON.stringify(body),credentials:'omit',cache:'no-store',redirect:'error',signal:controller.signal});
  if(!current(e))throw Error('Session changed.');
  if(r.status===401){reset();status('Authorization expired or device access changed. Enter an authorized key.');throw Error('Authorization expired or device access changed.');}
  let data;try{data=await r.json()}catch{throw Error('Coordinator response unavailable.');}
  if(!current(e))throw Error('Session changed.');
  if(!r.ok)throw Error(typeof data.error?.message==='string'?data.error.message:'Request declined.');
  return data;
 }finally{inflight.delete(controller);}
}
async function refreshModels(e=epoch){
 if(!key())return;
 try{
  const r=await request('/v1/models',undefined,key(),e);if(!current(e))return;
  if(!Array.isArray(r.data))throw Error('Invalid model list.');
  const select=$('model'),previous=select.value;select.replaceChildren();
  for(const m of r.data){if(typeof m?.id!=='string')continue;select.appendChild(new Option(m.id,m.id));}
  if([...select.options].some(x=>x.value===previous)){select.value=previous;status('Models refreshed.');}
  else{const opt=new Option(previous+' — unavailable',previous);opt.disabled=true;select.appendChild(opt);select.value=previous;status('Selected model is unavailable. Choose an available model explicitly.');}
  controls();
 }catch(err){if(current(e)){status(err.message);controls();}}
}
async function refresh(e=epoch){
 const rows=$('keys');rows.replaceChildren();
 try{
  const data=await request('/api/issued-keys',undefined,undefined,e);if(!current(e))return;
  for(const row of data.keys){
   const line=document.createElement('div'),text=document.createElement('span'),rev=document.createElement('button');
   text.textContent=row.name+' — '+(row.revoked?'revoked':row.expires_in+' sec remaining');
   rev.textContent='Revoke';rev.disabled=row.revoked;
   rev.addEventListener('click',async()=>{if(!current(e)||busy||!window.confirm('Revoke this key for every holder?'))return;
    rev.disabled=true;try{await request('/api/revoke-key',{id:row.id},undefined,e);if(!current(e))return;if(issuedId===row.id){reset();status('Key revoked.');await refresh();}else await refresh(e);}catch(err){if(current(e)){$('keyInfo').textContent=err.message;rev.disabled=false;}}});
   line.append(text,rev);rows.append(line);
  }
  if(!data.keys.length)rows.textContent='No issued keys.';
 }catch(err){if(current(e))rows.textContent=err.message;}
}
$('issue').addEventListener('click',async()=>{if(busy)return;
 reset();const e=epoch;busy=true;controls();
 try{const scope=$('scope').value;const models=scope==='all'?['qwenpool/auto','qwenpool/local-model','qwenpool/swift-iq3','qwenpool/swift-iq4','qwenpool/basalt-iq3','qwenpool/glimmer-1.5','qwenpool/kicad-4b','qwenpool/demo']:[scope];const r=await request('/api/issue-key',{name:'Browser session',models},undefined,e);if(!current(e))return;
  if(typeof r.key!=='string'||typeof r.key_id!=='string')throw Error('Invalid key response.');$('key').value=r.key;issuedId=r.key_id;$('keyInfo').textContent='Key created. Copy it now if you need it elsewhere.';
  // A selected named scope is explicit, not a reason to silently choose Auto.
  if(scope!=='all'&&scope!=='qwenpool/auto')$('model').replaceChildren(new Option(scope,scope));
  await refresh(e);await refreshModels(e);
 }catch(err){if(current(e))$('keyInfo').textContent=err.message;}
 finally{if(current(e)){busy=false;controls();}}
});
$('key').addEventListener('input',()=>{reset(false);status('Key changed. Previous chat cleared. Refresh models before choosing a named model.');});
$('forget').addEventListener('click',()=>{reset();$('keyInfo').textContent='Forgot this browser key. Revoke it above if needed.';status('Local chat cleared. An already submitted job may still be running; do not blindly retry.');});
$('refresh').addEventListener('click',()=>{if(!busy)refresh();});
$('models').addEventListener('click',()=>{if(!busy)refreshModels();});
$('model').addEventListener('change',controls);
$('clear').addEventListener('click',()=>{if(busy)return;messages=[];$('conversation').replaceChildren();$('prompt').value='';status('New chat.');});
$('send').addEventListener('click',async()=>{
 if(busy)return;
 const prompt=$('prompt').value.trim(),bearer=key(),model=$('model').selectedOptions[0];
 if(!prompt||!bearer||!model||model.disabled){status('Enter a message, valid key and available model.');return}
 const pending=[...messages,{role:'user',content:prompt}];
 const inputBudget=32+pending.reduce((n,m)=>n+16+new TextEncoder().encode(m.content).length,0);
 if(inputBudget>4096){status('Context budget reached. Start a new chat.');return}
 const e=epoch;busy=true;controls();$('prompt').value='';chat('user',prompt);status('Waiting for approved worker.');
 try{const r=await request('/v1/chat/completions',{model:model.value,messages:pending,max_tokens:256},bearer,e);if(!current(e))return;
  const text=r.choices?.[0]?.message?.content;if(typeof text!=='string')throw Error('Invalid completion.');chat('assistant',text);messages.push({role:'user',content:prompt},{role:'assistant',content:text});status('Complete.');
 }catch(err){if(current(e))status(err.message+' Do not blindly retry an uncertain request.');}
 finally{if(current(e)){busy=false;controls();}}
});
window.addEventListener('pagehide',()=>{reset();status('Session cleared.');});
window.addEventListener('pageshow',event=>{if(event.persisted){reset();status('Session cleared. Enter your key again.');}});
controls();
