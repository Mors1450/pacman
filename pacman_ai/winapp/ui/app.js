'use strict';
const $ = id => document.getElementById(id);
function el(tag, cls, text, ...kids){const e=document.createElement(tag);if(cls)e.className=cls;if(text!=null)e.textContent=text;for(const k of kids)if(k)e.append(k);return e}
function clear(n){while(n.firstChild)n.removeChild(n.firstChild)}
async function api(path, body){
  const o = body === undefined ? {} : {method:'POST', headers:{'X-PacMan':'1','Content-Type':'application/json'}, body:JSON.stringify(body)};
  const r = await fetch(path, o); let j = {}; try{ j = await r.json() }catch(e){}
  if(!r.ok) throw new Error(j.error || (path+' '+r.status)); return j;
}
const post = (p,b) => api(p,b);
let S = null, devices = null, voices = null, lastLog = '', filled = false;

// ---- tabs
function showTab(name){
  $('app').classList.toggle('jvmode', name==='pakman'); document.body.classList.toggle('jvbody', name==='pakman');
  document.querySelectorAll('.tab').forEach(b => b.classList.toggle('on', b.dataset.tab === name));
  document.querySelectorAll('.tabpane').forEach(p => p.classList.toggle('on', p.id === 'tab-'+name));
  if(name==='home') loadLists();
  if(name==='voice'){ loadDevices(); loadVoiceLog() } if(name==='ai'){ loadPerformance(); loadAIProviders() } if(name==='activity') loadActivity(); if(name==='health'){ loadHealth(); tbLoad(); tbTargets(); suLoad() } if(name==='evolve') loadEvolve(); if(name==='memory') loadMemory();
  if(name==='screen' && screenLive) refreshScreenPreview();
  if(name==='security') loadPerms(); if(name==='settings'){ loadImports(); loadVault() } if(name==='voice'||name==='ai'||name==='settings'||name==='security'||name==='evolve') fillSettings(true);
}
document.querySelectorAll('.tab').forEach(b => b.onclick = () => showTab(b.dataset.tab));

// ---- Home: your lists (to-do, shopping, ...)
function renderLists(d){
  const box=$('lists'); clear(box); const ls=(d&&d.lists)||[];
  if(!ls.length){ box.append(el('div','dim','No lists yet. Type items below, or say "add milk to my shopping list".')); return }
  for(const L of ls){
    box.append(el('div','listname',L.name));
    for(const it of L.items){
      const r=el('div','row listitem'); const cb=document.createElement('input'); cb.type='checkbox'; cb.checked=it.done;
      cb.setAttribute('aria-label',(it.done?'Untick ':'Tick ')+it.item+' on '+L.name);
      cb.onchange=async()=>{ try{ renderLists(await post('/api/app/lists',{action:cb.checked?'done':'undone',id:it.id})) }catch(e){toast(e.message)} };
      const t=el('span',it.done?'dim':null,it.item+(it.due&&!it.done?'  (due '+it.due+')':''));
      const x=el('button','ghost','Remove'); x.setAttribute('aria-label','Remove '+it.item+' from '+L.name);
      x.onclick=async()=>{ try{ renderLists(await post('/api/app/lists',{action:'remove',id:it.id})) }catch(e){toast(e.message)} };
      r.append(cb,t,x); box.append(r) } } }
async function loadLists(){ try{ renderLists(await api('/api/app/lists')) }catch(e){} }
$('list-add').onclick=async()=>{ try{ const r=await post('/api/app/lists',{action:'add',list:$('list-name').value||'to-do',items:$('list-items').value});
  $('list-items').value=''; toast(r.message); renderLists(r) }catch(e){toast(e.message)} };

// ---- settings binding: every element with id s-<key> is a setting
function settingEls(){return [...document.querySelectorAll('[id^="s-"]')]}
function keyOf(e){return e.id.slice(2)}
function fillSettings(force){
  if(!S) return;
  for(const e of settingEls()){
    if(!force && filled) continue;
    if(document.activeElement === e) continue;
    const v = S.settings[keyOf(e)];
    if(e.type === 'checkbox') e.checked = !!v;
    else if(Array.isArray(v)) e.value = v.join(', ');
    else if(v != null) e.value = String(v);
  }
  filled = true;
}
async function saveSetting(e){
  const key = keyOf(e); let val;
  if(e.type === 'checkbox') val = e.checked;
  else if(e.type === 'number') val = e.value === '' ? null : Number(e.value);
  else val = e.value;
  try{ const r = await post('/api/app/setting', {key, value: val}); e.classList.remove('bad'); if(r.note) toast(r.note) }
  catch(err){ e.classList.add('bad'); toast(err.message); }
}
for(const e of settingEls()) e.onchange = () => saveSetting(e);
async function loadPerformance(){
  const summary=$('performance-summary'), advice=$('performance-advice');
  if(!summary||!advice) return;
  summary.textContent='Loading measured performance…';
  advice.textContent='';
  try{
    const r=await api('/api/app/performance'), s=r.summary||{};
    if(!s.requests){
      summary.textContent='No requests recorded yet. Ask Pakman a few questions or give it a task, then refresh.';
    } else {
      const lines=[
        s.requests+' recent requests',
        'Typical response: '+Number(s.p50||0).toFixed(2)+'s median',
        'Slower requests: '+Number(s.p95||0).toFixed(2)+'s at p95 · worst '+Number(s.worst||0).toFixed(2)+'s'
      ];
      if(s.avg_llm_secs!==undefined) lines.push('Model: '+Number(s.avg_llm_secs).toFixed(2)+'s average · '+Number(s.avg_calls||0).toFixed(1)+' model calls per request');
      if(s.avg_build_secs!==undefined) lines.push('Prompt preparation: '+Number(s.avg_build_secs).toFixed(2)+'s average · '+Number(s.avg_prompt_chars||0).toLocaleString()+' characters');
      if(s.slowest_call!==undefined) lines.push('Slowest single model call: '+Number(s.slowest_call).toFixed(2)+'s');
      summary.textContent=lines.join('\n');
    }
    advice.textContent=(r.advice||[]).join(' ');
    const tr=$('performance-traces');
    if(tr){
      const t=r.traces||{};
      const lines=[(t.total||0)+' recorded task traces · '+(t.completed||0)+' completed · '+(t.failed||0)+' failed'];
      for(const p of (t.by_provider||[])) lines.push(p.provider+(p.model?(' / '+p.model):'')+': '+p.n+' runs · '+Math.round(Number(p.avg_secs||0)*100)/100+'s average · '+p.status);
      for(const x of (t.recent||[]).slice(0,8)) lines.push('#'+x.id+' · '+x.status+' · '+(x.provider||'unknown provider')+(x.model?(' / '+x.model):'')+' · '+(x.agent||'generalist')+' · '+Number(x.elapsed||0).toFixed(2)+'s · '+(x.step_count||0)+' tool steps');
      tr.textContent=lines.join('\\n');
    }
    const sr=$('performance-strategy');
    if(sr) sr.textContent=r.strategy||'No provider strategy data available yet.';
  }catch(e){
    summary.textContent='Performance data unavailable: '+e.message;
  }
}
if($('performance-refresh')) $('performance-refresh').onclick=loadPerformance;
// ---- AI providers & routing (gui.ai_providers_view / ai_providers_action)
let AIP=null;
const money=v=>v==null?'?':(v>0&&v<0.0001)?'<$0.0001':'$'+(v<0.01&&v>0?v.toFixed(4):v.toFixed(2));
async function aipAct(body){ try{ const r=await post('/api/app/aiprov',body); if(r&&r.message) toast(r.message); return r }catch(e){ toast(e.message); return null } }
async function loadAIProviders(){
  try{ AIP=await api('/api/app/aiprov') }catch(e){ return }
  const sum=$('aip-sum'); clear(sum);
  const modeTxt={auto:'Automatic local models',local:'Local only',hybrid:'Hybrid (local first)',cloud:'Cloud only'}[AIP.mode]||AIP.mode;
  sum.append(el('span','pill','Mode: '+modeTxt), el('span','pill'+(AIP.allow_paid?' warn':''),AIP.allow_paid?'Paid cloud calls: allowed':'Paid cloud calls: off'),
    el('span','pill','Cloud spend today: '+money(AIP.spent_today)+(AIP.budget>0?(' of '+money(AIP.budget)):' (no limit)')),
    el('span','pill','This month: '+money(AIP.spent_month)+(AIP.budget_month>0?(' of '+money(AIP.budget_month)):' (no limit)')),
    el('span','pill',AIP.share_context?'Cloud sees memories: yes':'Cloud sees memories: no'), AIP.last?el('span','pill','Last answer: '+AIP.last.provider+(AIP.last.model?(' / '+AIP.last.model):'')):null);
  if(AIP.last&&AIP.last.reason) sum.append(el('div','dim small','Why: '+AIP.last.reason));
  const tb=$('aip-rows'); clear(tb);
  for(const p of AIP.providers){
    const tr=el('tr'); const name=el('td',null,null,el('b',null,p.label), el('div','dim small',(p.kind==='local'?'On this PC':'Cloud')+(p.note?(' - '+p.note):'')),
      p.privacy?el('div','small aipriv '+(p.privacy.leaves_pc?'cloud':'local'),(p.privacy.leaves_pc?'Leaves this PC: ':'Private: ')+p.privacy.summary):null);
    const stTxt={ready:'Ready',disabled:'Switched off',needs_key:'Needs a key',bad_key:'Key rejected - paste a new one',cooling_down:'Busy or unreachable - retrying in a minute',no_model:'Pick a model',not_running:'Not running / not set up'}[p.state]||(p.available?'Ready':'Not set up');
    const ob=p.observed||{}; const st=el('td',p.state==='ready'?'ok':(p.state==='bad_key'?'bad':'dim'),stTxt,
      ob.calls?el('div','dim small',ob.calls+' call'+(ob.calls===1?'':'s')+(ob.failures?(', '+ob.failures+' failed'):'')+(ob.latency_s!=null?(', ~'+ob.latency_s+' s'):'')):null,
      ob.last_error?el('div','bad small','Last error: '+ob.last_error):null);
    const mi=el('input'); mi.value=p.model||''; mi.placeholder=p.default_model||'model name'; mi.setAttribute('list','aip-ml-'+p.id); mi.maxLength=120;
    const dl=el('datalist'); dl.id='aip-ml-'+p.id;
    mi.onchange=()=>aipAct({action:'model',id:p.id,model:mi.value}).then(loadAIProviders);
    const load=el('button','ghost mini','Load models'); load.onclick=async()=>{ load.textContent='Loading…'; const r=await aipAct({action:'models',id:p.id}); clear(dl); for(const m of (r&&r.models)||[]){ const o=el('option'); o.value=m; dl.append(o) } load.textContent=r&&r.ok?((r.models.length)+' models'):'Failed'; if(r&&!r.ok) toast(r.error) };
    const price=p.kind==='cloud'?el('div','dim small',p.price?('~'+money(p.price[0])+' in / '+money(p.price[1])+' out per 1M tokens (estimate, '+AIP.prices_as_of+')'):'price unknown - set brain.prices'):null;
    const md=el('td',null,null,mi,dl,load,price);
    let keyCell;
    if(p.needs_key){ const ki=el('input'); ki.type='password'; ki.placeholder=p.key_set?'saved in Vault - paste to replace':'paste API key'; ki.autocomplete='off';
      const kb=el('button','ghost mini','Save'); kb.onclick=async()=>{ const r=await aipAct({action:'key',id:p.id,key:ki.value}); ki.value=''; if(r) loadAIProviders() };
      keyCell=el('td',null,null,ki,kb) } else keyCell=el('td','dim small','No key needed');
    const on=el('input'); on.type='checkbox'; on.checked=p.enabled; on.title='Use this provider'; on.onchange=()=>aipAct({action:'enable',id:p.id,on:on.checked}).then(loadAIProviders);
    const tbtn=el('button','ghost mini','Test'); const tres=el('div','small');
    tbtn.onclick=async()=>{ tres.textContent='Testing…'; const r=await aipAct({action:'test',id:p.id,model:mi.value}); tres.className='small '+(r&&r.ok?'ok':'bad');
      tres.textContent=r?(r.ok?('Works: '+r.model+' answered in '+r.secs+' s'):('Failed: '+r.error)):'Failed' };
    tr.append(name, st, md, keyCell, el('td',null,null,el('label','check',null,on,document.createTextNode(' on')),tbtn,tres)); tb.append(tr);
  }
  const rt=$('aip-routes'); clear(rt);
  for(const [task,label] of AIP.tasks){ const inp=el('input'); inp.value=AIP.routes[task]||''; inp.placeholder='automatic'; inp.setAttribute('list','aip-route-opts'); inp.maxLength=160;
    inp.onchange=()=>aipAct({action:'route',task,value:inp.value}).then(loadAIProviders); rt.append(el('label',null,label,inp)) }
  const ar=$('aip-agent-routes'); if(ar && !ar.contains(document.activeElement)){ clear(ar);   // never rebuild under someone typing
    for(const [agent,label] of AIP.agents||[]){ const inp=el('input'); inp.value=(AIP.agent_routes||{})[agent]||''; inp.placeholder='follow task routing'; inp.setAttribute('list','aip-route-opts'); inp.maxLength=160;
      inp.dataset.agent=agent; inp.onchange=()=>aipAct({action:'agent_route',agent,value:inp.value}).then(loadAIProviders); ar.append(el('label',null,label,inp)) } }
  const ro=$('aip-route-opts'); clear(ro);
  for(const p of AIP.providers){ const o=el('option'); o.value=p.id; ro.append(o); if(p.model){ const o2=el('option'); o2.value=p.id+':'+p.model; ro.append(o2) } }
  const bi=$('aip-budget'); if(document.activeElement!==bi) bi.value=AIP.budget;
  const bm=$('aip-budget-month'); if(bm&&document.activeElement!==bm) bm.value=AIP.budget_month||0;
  $('aip-share').checked=AIP.share_context;
  const us=$('aip-usage'); clear(us);
  if(!AIP.usage.length) us.textContent='No AI calls yet today.';
  for(const u of AIP.usage) us.append(el('div',null,u.provider+(u.model?(' / '+u.model):'')+': '+u.calls+' call'+(u.calls===1?'':'s')+', '+(u.tin+u.tout)+' tokens'+(u.estimated?' (estimated)':'')+(u.kind==='cloud'?(', '+money(u.cost)+(u.priced?'':' (price unknown: counted at the cautious fallback rate)')):' (local, free)')));
  const mo=$('aip-month'); if(mo){ clear(mo); if(!(AIP.month||[]).length) mo.textContent='No AI calls this month.';
    for(const u of AIP.month||[]) mo.append(el('div',null,u.provider+': '+u.calls+' call'+(u.calls===1?'':'s')+', '+(u.tin+u.tout)+' tokens'+(u.estimated_calls?(' ('+u.estimated_calls+' estimated)'):'')+(u.failed?(', '+u.failed+' failed'):'')+(u.kind==='cloud'?(', '+money(u.cost)):' (local, free)'))) }
}
async function checkThisPC(refresh){
  const out=$('aip-hw-out'); if(!out) return; clear(out); out.textContent='Measuring this PC…';
  const r=await aipAct({action:'hardware',refresh:!!refresh}); clear(out); if(!r||!r.ok){ out.textContent='Could not read this PC\'s hardware.'; return }
  out.append(el('div',null,'This PC: '+r.hardware.line));
  for(const a of r.advice||[]) out.append(el('div','warn',a));
  if(!r.ollama_running) out.append(el('div','dim','Ollama is not running, so downloads are unavailable until it starts.'));
  for(const x of r.recommendations||[]){
    const row=el('div','aiprec',null,el('b',null,x.label+': '),el('span',null,x.model||'nothing suitable'),x.model?el('span','dim',x.installed?' (installed)':(' (about '+x.download_gb+' GB)')):null,el('div','dim small',x.why));
    if(x.model&&!x.installed&&r.ollama_running){ const b=el('button','ghost mini','Download'); let armed=false;
      b.onclick=async()=>{ if(!armed){ armed=true; b.textContent='Download about '+x.download_gb+' GB? Click again to confirm'; setTimeout(()=>{ armed=false; b.textContent='Download' },8000); return }
        b.disabled=true; const res=await aipAct({action:'pull',model:x.model,confirm:true}); b.textContent=res&&res.ok?'Downloading - see "Download a model"':'Failed'; if(res&&res.ok) poll() };
      row.append(b) }
    out.append(row) }
  if((r.installed||[]).length){ out.append(el('div',null,'Installed models on this PC:')); for(const v of r.installed) out.append(el('div','dim small',v.model+': '+v.note)) }
}
if($('aip-hw')) $('aip-hw').onclick=()=>checkThisPC(true);
if($('aip-refresh')) $('aip-refresh').onclick=loadAIProviders;
if($('aip-budget')) $('aip-budget').onchange=()=>aipAct({action:'budget',usd:Number($('aip-budget').value)}).then(loadAIProviders);
if($('aip-budget-month')) $('aip-budget-month').onchange=()=>aipAct({action:'budget_month',usd:Number($('aip-budget-month').value)}).then(loadAIProviders);
if($('aip-share')) $('aip-share').onchange=()=>aipAct({action:'share',on:$('aip-share').checked}).then(loadAIProviders);
if($('provider-check')) $('provider-check').onclick = async()=>{
  const out=$('provider-status'); out.textContent='Checking configured providers…'; out.className='small';
  try{ const p=await api('/api/app/providers'); const models=await api('/api/app/models'); const rows=Object.entries(p).filter(([k])=>k!=='offline').map(([k,v])=>k+': '+(v.ok?(v.checked?'connected':'configured; connection not checked'):'not connected'+(v.error?' — '+v.error:'')));
    const catalog=models.map(m=>m.provider+': '+m.id+(m.local?' (local)':' (cloud)'));
    const lists={openai:$('openai-model-options'),gemini:$('gemini-model-options'),openai_compatible:$('compatible-model-options')};
    for(const [provider,list] of Object.entries(lists)){
      clear(list);
      for(const model of models.filter(m=>m.provider===provider)){
        const option=el('option'); option.value=model.id; list.append(option);
      }
    }
    out.textContent=(rows.join(' · ')||'No providers configured')+(catalog.length?' | Models: '+catalog.join(', '):''); out.className='small '+(Object.values(p).some(v=>v.ok)?'ok':'');
  }catch(e){out.textContent=e.message;out.className='small bad'}
};
document.querySelectorAll('[data-goto]').forEach(b=>b.addEventListener('click',()=>{ const t=document.querySelector('.tab[data-tab='+b.dataset.goto+']'); if(t) t.click(); else showTab(b.dataset.goto) }));
function toast(msg){ if(document.body.classList.contains('jvbody')){ const d=$('jv-dot'); if(d){ d.classList.add('bad'); d.title=String(msg).slice(0,200) } return }
  const b=$('banner');b.textContent=msg;b.hidden=false;clearTimeout(toast.t);toast.t=setTimeout(()=>{b.hidden=true},6000)}

// ---- dropdowns that depend on the machine
function fillSelect(sel, items, current, autoLabel){
  clear(sel);
  if(autoLabel){const o=el('option',null,autoLabel);o.value='auto';sel.append(o)}
  for(const it of items){const o=el('option',null,it.label||it);o.value=it.value||it;sel.append(o)}
  if(current && ![...sel.options].some(o=>o.value===current)){const o=el('option',null,current+' (not connected)');o.value=current;sel.append(o)}
  sel.value = current || (autoLabel?'auto':'');
}
function renderHardwareInventory(h){
  const sections=[
    ['displays','device-displays',d=>d.name+(d.width&&d.height?' · '+d.width+'×'+d.height:'')+(d.refresh_hz?' · '+d.refresh_hz+' Hz':'')],
    ['printers','device-printers',d=>d.name+' · '+(d.status||'status unknown')],
    ['cameras','device-cameras',d=>d.name+' · '+(d.status||'status unknown')],
    ['bluetooth','device-bluetooth',d=>d.name+' · '+(d.status||'status unknown')],
    ['storage','device-storage',d=>(d.drive?d.drive+': ':'')+(d.label||'Local volume')+' · '+(d.free_bytes==null?'space unknown':(d.free_bytes/1073741824).toFixed(1)+' GB free of '+(d.size_bytes/1073741824).toFixed(1)+' GB')]
  ];
  for(const [key,id,format] of sections){
    const target=$(id); if(!target) continue; clear(target);
    const rows=h&&h[key]||[];
    if(!rows.length) target.append(el('div','dim','No devices reported.'));
    for(const item of rows) target.append(el('div','secrow',format(item)));
    if(h&&h.errors&&h.errors[key]) target.append(el('div','small dim','Unavailable: '+h.errors[key]));
  }
  const status=$('device-status');
  if(status) status.textContent=h&&h.supported?'Windows inventory refreshed': 'Windows hardware inventory is unavailable on this platform';
  if(h&&h.errors&&h.errors.inventory&&status) status.textContent='Inventory error: '+h.errors.inventory;
}
async function loadHardwareInventory(){
  const status=$('device-status'); if(status) status.textContent='Reading Windows device inventory…';
  try{ const data=await api('/api/app/devices'); renderHardwareInventory(data.hardware||{}); }
  catch(e){ if(status) status.textContent='Could not load device inventory: '+e.message; }
}
$('device-refresh').onclick=loadHardwareInventory;
document.querySelector('[data-tab=devices]').addEventListener('click',loadHardwareInventory);

async function loadDevices(){
  try{ voices = await api('/api/app/voices'); renderVoiceStatus(voices.status||{}) }catch(e){ return }
  try{ devices = await api('/api/app/devices') }catch(e){ return }
  if(!S){ setTimeout(loadDevices, 500); return }       // the page's first state hasn't arrived yet: try again shortly
  const mark = d => ({value:d.name, label:d.name+(d.default?'  (Windows default)':'')});
  fillSelect($('s-audio.input_device'), devices.inputs.filter(d=>!d.virtual).map(mark), S.settings['audio.input_device'], 'Automatic (the one Windows uses)');
  fillSelect($('s-audio.output_device'), devices.outputs.filter(d=>!d.virtual).map(mark), S.settings['audio.output_device'], 'Automatic (the one Windows uses)');
  const pv = $('s-voice.piper_voice'); fillSelect(pv, voices.piper, S.settings['voice.piper_voice'], 'Automatic');
  {const vp=$('vp-pick'); if(vp && document.activeElement!==vp){ const cur=vp.value; clear(vp); for(const c of voices.catalog||[]) { const o=el('option',null,c.label+(c.installed?'  ✓ installed':'  ('+c.mb+' MB)')); o.value=c.id; vp.append(o) } if(cur) vp.value=cur }
   const d=voices.download||{}; const st=$('vp-status'); if(st) st.textContent=d.error?('Failed: '+d.error):(d.voice?(d.done?('Now using '+d.voice+' ✓'):('Downloading '+d.voice+'… '+d.pct+'%')):''); const gb=$('vp-get'); if(gb) gb.disabled=!d.done}
  const sv = $('s-voice.sapi_voice'); fillSelect(sv, voices.sapi, S.settings['voice.sapi_voice'], 'Windows default'); if(!S.settings['voice.sapi_voice']) sv.value='auto';
  renderVoiceStatus(voices.status||{});
  const vm = $('s-voice.vosk_model'); fillSelect(vm, voices.models.map(m=>({value:m.path,label:m.name})), S.settings['voice.vosk_model'], 'Automatic (best installed)');
  if(devices.error) toast('Audio problem: '+devices.error);
}
$('s-voice.sapi_voice').onchange = e => { post('/api/app/setting',{key:'voice.sapi_voice', value: e.target.value==='auto'?'':e.target.value}).catch(x=>toast(x.message)) };

// ---- Pakman's voice: what really speaks (from the engine itself, never assumed)
function renderVoiceStatus(st){
  const set=(id,t)=>{ const e=$(id); if(e && e.textContent!==t) e.textContent=t };
  if(st.error){ set('vs-health','Unknown: '+st.error); return }
  set('vs-engine', st.engine==='piper'?'Piper (offline neural voice)':'Windows speech (SAPI)');
  set('vs-voice', st.voice||'?'); set('vs-accent', (st.accent_name||st.accent||'unknown')+(st.british?' ✓':''));
  set('vs-installed', st.default_installed?('Yes – '+st.default_voice):('No – '+st.default_voice+' is missing'));
  set('vs-compute', st.compute||''); set('vs-health', st.healthy?'Working':'Problem – see the error below');
  set('vs-error', st.last_error||'none');
  const fb=$('vs-fallback'); const msg=st.fallback||st.note||''; fb.hidden=!msg; if(fb.textContent!==msg) fb.textContent=msg;
}
function renderVoiceLive(){ const v=(S&&S.voice)||{};
  const set=(id,t)=>{ const e=$(id); if(e && e.textContent!==t) e.textContent=t };
  set('vs-state', v.speaking?('Speaking'+(v.saying?': “'+v.saying.slice(0,60)+'”':'')):(v.listening?'Listening':(v.running?'Idle':'Voice is off')));
  set('vs-mic', !v.running?'not in use (voice is off)':(v.mic&&v.mic.age<=5?('delivering audio (level '+(v.mic.level??v.mic.peak??'?')+')'):'no audio from the microphone'));
  set('vs-speaker', (v.problems||[]).find(p=>/speaker|hear/i.test(p))||'no problem reported');
}
$('t-preview').onclick=async()=>{ const o=$('r-preview'); o.textContent='Playing…'; o.className='small';
  try{ const r=await post('/api/app/test',{kind:'preview'}); o.textContent=r.ok?('Playing '+r.voice+' ('+r.accent+')'):(r.error||'failed'); o.className='small '+(r.ok?'ok':'bad') }catch(e){ o.textContent=e.message; o.className='small bad' } };
$('t-conv').onclick=async()=>{ const o=$('r-preview'); try{ const r=await post('/api/app/test',{kind:'conversation'}); o.textContent=r.ok?r.message:(r.error||'failed'); o.className='small '+(r.ok?'ok':'bad') }catch(e){ o.textContent=e.message; o.className='small bad' } };

// ---- tests
function testBtn(id, kind, out){ $(id).onclick = async () => { const o=$(out); o.textContent='testing…'; o.className='small';
  try{ const r = await post('/api/app/test',{kind});
    if(kind==='mic'){ o.textContent = r.ok ? ('Heard '+r.verdict+' on “'+r.device+'”'+(r.peak<60?' – check the mute switch / Windows microphone privacy':'')) : (r.error||'no microphone worked'); o.className = 'small '+(r.ok&&r.peak>=60?'ok':'bad') }
    else { o.textContent = r.ok ? (kind==='speaker'?'Did you hear a beep?':'Playing…') : (r.error||'failed'); o.className='small '+(r.ok?'ok':'bad') }
  }catch(e){o.textContent=e.message;o.className='small bad'} } }
$('t-findmic').onclick = async()=>{ const o=$('r-mic'); o.textContent='Say "testing one two three" now...'; o.className='small'; try{ const r=await post('/api/app/test',{kind:'findmic'}); o.textContent=r.message+(r.heard?'  (heard: '+r.heard+')':''); o.className='small '+(r.ok?'ok':'bad'); if(r.ok) loadDevices() }catch(e){ o.textContent=e.message; o.className='small bad' } };
$('t-acheck').onclick=async()=>{ try{ await post('/api/app/audiocheck',{}) }catch(e){} poll() };
function renderAudioCheck(){ const a=S&&S.audiocheck, ol=$('ac-steps'), pr=$('ac-prompt'); ol.hidden=!a; pr.hidden=!(a&&a.prompt); if(!a) return;
  if(pr.textContent!==a.prompt) pr.textContent=a.prompt||''; const sig=JSON.stringify(a.steps)+a.running; if(ol.dataset.sig===sig) return; ol.dataset.sig=sig; clear(ol);
  const icon={pass:'✔',fail:'✖',warn:'!',skip:'–','':a.running?'…':''};
  for(const st of a.steps){ const li=el('li','acstep '+(st.status||'wait')); li.append(el('span','acicon',icon[st.status]||''), el('b','',st.name), el('span','acdetail',st.detail?(' - '+st.detail):'')); ol.append(li) }
  $('t-acheck').textContent=a.running?'Checking…':'Run the full audio check' }
$('t-hear').onclick=async()=>{ try{ await post('/api/app/hearcheck',{answer:'start'}) }catch(e){} showTab('pakman'); poll() };
$('t-allspk').onclick=async()=>{ const box=$('r-allspk'); clear(box); const sel=$('s-audio.output_device'); const devs=[...sel.options].map(o=>o.value).filter(v=>v&&v!=='auto');
  if(!devs.length){ box.textContent='No speakers listed yet - open this page again in a few seconds.'; return }
  for(const d of devs){ const line=el('div',null,'🔊 Playing a beep on: '+d+' …'); box.append(line); try{ const r=await post('/api/app/test',{kind:'speaker',device:d}); line.textContent=(r.ok?'Beeped on: ':'Failed on: ')+d }catch(e){ line.textContent='Failed on: '+d } await new Promise(r=>setTimeout(r,700)) }
  const tip=el('div','ok','Which one did you hear? Click it:'); box.append(tip);
  for(const d of devs){ const b=el('button','mini',d); b.onclick=async()=>{ sel.value=d; await saveSetting(sel); tip.textContent='Using '+d+'. Press "Hear the voice" to check.' }; box.append(b) } };
testBtn('t-mic','mic','r-mic'); testBtn('t-speaker','speaker','r-speaker'); testBtn('t-voice','voice','r-speaker');

// ---- chat
let pend=[];
function renderChips(){ for(const id of ['chips','jv-chips']){ const c=$(id); clear(c); pend.forEach((f,i)=>{ const b=el('span','chip',f.name+' ✕'); b.onclick=()=>{ pend.splice(i,1); renderChips() }; c.append(b) }) } }
async function addFile(f){
  if(f.size>20*1024*1024){ toast('That file is over 20 MB'); return }
  const buf=new Uint8Array(await f.arrayBuffer()); let bin=''; for(let i=0;i<buf.length;i+=0x8000) bin+=String.fromCharCode.apply(null,buf.subarray(i,i+0x8000));
  try{ const r=await post('/api/app/upload',{name:f.name||'pasted.png',data:btoa(bin)}); pend.push({name:r.name,path:r.path}); renderChips() }catch(e){ toast(e.message) } }
$('attach').onclick=()=>$('filepick').click();
$('filepick').onchange=async e=>{ for(const f of e.target.files) await addFile(f); e.target.value='' };
document.addEventListener('dragover',e=>e.preventDefault());
document.addEventListener('drop',async e=>{ e.preventDefault(); for(const f of (e.dataTransfer&&e.dataTransfer.files)||[]) await addFile(f) });
$('ask').addEventListener('paste',async e=>{ for(const it of (e.clipboardData&&e.clipboardData.items)||[]) if(it.kind==='file'){ const f=it.getAsFile(); if(f){ e.preventDefault(); await addFile(f) } } });
function growAsk(){ const a=$('ask'); a.style.height='auto'; a.style.height=Math.min(a.scrollHeight,160)+'px' }
$('ask').addEventListener('input',growAsk);
$('ask').addEventListener('keydown',e=>{ if(e.key==='Enter' && !e.shiftKey && !e.isComposing){ e.preventDefault(); $('askform').requestSubmit() } });
let sending=false;
async function sendText(t, files){
  if(sending) return; sending=true; $('sendbtn').disabled=true;
  try{ const r = await post('/api/app/send',{text:t,files:files||[]}); if(!r.ok){ toast(r.error||'Could not send'); return false } return true }
  catch(x){ toast('Not sent: '+x.message); return false }
  finally{ sending=false; $('sendbtn').disabled=false; poll() } }
async function submitFrom(ta){ const t=ta.value.trim(); if(!t && !pend.length) return;
  const keepPend=pend.slice(); const files=pend.map(f=>f.path); ta.value=''; growAsk(); growJv(); pend=[]; renderChips();
  const ok = await sendText(t, files);
  if(!ok){ if(!ta.value) ta.value=t; pend=keepPend; renderChips(); growAsk(); growJv() } }     // a failed send never eats what you typed
$('askform').onsubmit = e => { e.preventDefault(); submitFrom($('ask')) };
$('stopgen').onclick = async()=>{ try{ await post('/api/app/stop',{}) }catch(e){toast(e.message)} poll() };
async function msgAction(m, action, extra){ try{ return await post('/api/app/msg',Object.assign({id:m.id, action}, extra||{})) }catch(e){ toast(e.message) } finally{ lastLog=''; poll() } }
async function copyText(t){ try{ await navigator.clipboard.writeText(t); toast('Copied') }catch(e){ const a=document.createElement('textarea'); a.value=t; document.body.append(a); a.select(); try{ document.execCommand('copy'); toast('Copied') }catch(x){ toast('Select the text and press Ctrl+C') } a.remove() } }
function fmtTime(ts){ const d=new Date(ts*1000); return d.toLocaleTimeString([], {hour:'2-digit',minute:'2-digit'}) }

// ---- safe markdown: builds DOM nodes with textContent only (never raw HTML), so a reply can never inject markup
function mdInline(parent, text){
  const re=/(\*\*[^*\n]+\*\*|`[^`\n]+`|\[[^\]\n]+\]\((https?:\/\/[^)\s]+)\))/g; let last=0, m;
  while((m=re.exec(text))){ if(m.index>last) parent.append(document.createTextNode(text.slice(last,m.index)));
    const t=m[0]; if(t.startsWith('**')) parent.append(el('strong',null,t.slice(2,-2)));
    else if(t.startsWith('`')) parent.append(el('code','icode',t.slice(1,-1)));
    else { const label=t.slice(1,t.indexOf('](')); parent.append(el('span','mdlink',label+' ('+m[2]+')')) }
    last=re.lastIndex }
  if(last<text.length) parent.append(document.createTextNode(text.slice(last)));
}
function mdInto(box, text, codeCopy){
  const parts=String(text||'').split('```');
  parts.forEach((p,i)=>{
    if(i%2===1){ const lang=(p.match(/^[a-zA-Z0-9+#-]*(?=\n)/)||[''])[0]; const code=p.slice(lang.length).replace(/^\n/,'').replace(/\s+$/,'');
      const wrap=el('div','codewrap'); if(lang) wrap.append(el('div','codelang',lang)); wrap.append(el('pre','codeblk',code));
      if(codeCopy){ const b=el('button','copy','Copy code'); b.onclick=()=>copyText(code); wrap.append(b) } box.append(wrap); return }
    let list=null;
    for(const raw of p.split('\n')){
      const line=raw.replace(/\s+$/,''); let m;
      if((m=line.match(/^\s*(?:[-*•]|\d+[.)])\s+(.*)$/))){ const ordered=/^\s*\d/.test(line);
        if(!list||list.tagName!==(ordered?'OL':'UL')){ list=el(ordered?'ol':'ul','mdlist'); box.append(list) }
        const li=el('li'); mdInline(li,m[1]); list.append(li); continue }
      list=null;
      if((m=line.match(/^\[\[image:(img-[0-9-]+\.(?:png|jpg))\]\]$/))){ const im=el('img','genimg'); im.alt='Picture made by Pakman'; im.src='/api/app/image?name='+encodeURIComponent(m[1]); box.append(im); continue }
      if((m=line.match(/^#{1,4}\s+(.*)$/))){ const h=el('div','mdh'); mdInline(h,m[1]); box.append(h); continue }
      if(!line.trim()){ if(box.lastChild && box.lastChild.className!=='mdgap') box.append(el('div','mdgap')); continue }
      const d=el('div','mdp'); mdInline(d,line); box.append(d) }
  });
}
function msgNode(m){
  const d=el('div','msg '+m.who);
  const body=el('div','body');
  if(m.who==='you') body.textContent=m.text; else mdInto(body, m.text, true);
  d.append(body);
  if(m.who!=='system'){
    const bar=el('div','msgbar'); bar.append(el('span','ts',fmtTime(m.ts)));
    const add=(label,fn)=>{ const b=el('button','copy',label); b.onclick=fn; bar.append(b) };
    if(m.who==='pacman'||m.who==='pakman'){ add('Copy',()=>copyText(m.text)); add('Regenerate',async()=>{ const r=await msgAction(m,'rewind'); if(r&&r.ok) await sendText(r.text) });
      if(m.rating) bar.append(el('span','dim small',m.rating>0?'rated good':'marked not what you meant'));
      else { add('Good',async()=>{ const r=await msgAction(m,'feedback',{rating:1}); if(r&&r.message) toast(r.message) });
             add('Not what I meant',async()=>{ const r=await msgAction(m,'feedback',{rating:-1}); if(r&&r.message) toast(r.message); $('ask').focus() }) } }
    if(m.who==='you'){ add('Edit',async()=>{ const r=await msgAction(m,'rewind'); if(r&&r.ok){ $('ask').value=r.text; growAsk(); $('ask').focus() } }) }
    add('Delete',()=>msgAction(m,'delete'));
    d.append(bar) }
  return d }
function renderLog(){
  const q=($('chatfind').value||'').toLowerCase();
  const sig = (S.conv||'')+(S.busy?'b':'i')+(S.live||'').length+JSON.stringify(S.transcript.map(m=>m.id||m.ts))+q; if(sig===lastLog) return; lastLog=sig;
  const log=$('log'); const wasEnd = log.scrollTop+log.clientHeight >= log.scrollHeight-60; const oldTop=log.scrollTop; clear(log);
  const rows=S.transcript.filter(m=>!q||m.text.toLowerCase().includes(q));
  if(!rows.length) log.append(el('div','msg system',q?'Nothing in this chat matches.':'Say “Hey Pakman” or type below.'));
  for(const m of rows) log.append(msgNode(m));
  if(S.busy){ if(S.live){ const t=el('div','msg pacman live'); t.append(el('div','body',S.live)); log.append(t) } else { const t=el('div','msg pacman thinking'); t.append(el('span','dots','Pakman is working')); log.append(t) } }
  log.scrollTop = q?0:(wasEnd?log.scrollHeight:oldTop);          // don't yank you to the bottom while you read older messages
}
$('chatsearch').onclick=()=>{ const f=$('chatfind'); f.hidden=!f.hidden; if(!f.hidden) f.focus(); else { f.value=''; lastLog=''; renderLog() } };
$('chatfind').oninput=()=>{ lastLog=''; renderLog() };
$('chatexport').onclick=()=>{ const t=S.transcript.map(m=>new Date(m.ts*1000).toLocaleTimeString()+'  '+m.who+': '+m.text).join('\n\n'); const a=document.createElement('a'); a.href=URL.createObjectURL(new Blob([t],{type:'text/plain'})); a.download='pakman-chat-'+new Date().toISOString().slice(0,10)+'.txt'; document.body.append(a); a.click(); a.remove() };
function renderApprovals(){
  const box=$('approvals'); const sig=JSON.stringify(S.approvals.map(a=>a.id)); if(box.dataset.sig===sig) return; box.dataset.sig=sig; clear(box);
  for(const a of S.approvals){
    const d=el('div','appr', (a.kind==='mission'?'An agent wants to, in ':'Pakman wants to: ')+a.summary+'  (risk level '+a.level+')');
    const r=el('div','row'); const y=el('button','primary','Approve'); const n=el('button','ghost','Deny');
    const decide=async(yes)=>{ y.disabled=n.disabled=true; try{ const q=await post('/api/app/approve',{id:a.id,approve:yes}); if(q&&q.message) toast(q.message) }catch(e){ toast(e.message) } box.dataset.sig=''; poll() };
    y.onclick=()=>decide(true); n.onclick=()=>decide(false);
    r.append(y,n); d.append(r); box.append(d);
  }
}
function renderSide(){
  const v=S.voice; $('voicestate').textContent = !v.enabled ? 'Off' : v.running ? (v.listening?'Listening…':'Waiting for “'+(v.wake_words||[])[0]+'”') : 'Starting…';
  $('voicestate').className='big '+(v.running?'ok':'dim');
  const peak=(v.mic&&v.mic.age<5)?v.mic.peak:0; $('meterbar').style.width=Math.min(100,Math.round(Math.sqrt(peak/32767)*140))+'%';
  $('micname').textContent = v.mic&&v.mic.device ? ('Microphone: '+v.mic.device+(v.mic.gain>1.05?'  (boost ×'+v.mic.gain+')':'')) : '';
  $('voicetoggle').textContent = v.enabled?'Stop listening':'Start listening';
  const pr=$('voiceproblems'); pr.textContent=[...v.problems, v.last_error].filter(Boolean).join('  ·  ');
  $('sys').textContent=S.system; $('statusline').textContent=S.status+'  ·  '+S.brain+'  ·  '+S.memories+' memories';
  const tasks=$('tasks'); clear(tasks); for(const t of S.tasks.slice(0,5)) tasks.append(el('div','small '+(t.status==='failed'?'bad':t.status==='done'?'ok':''), '#'+t.id+' '+t.title));
  const al=$('alerts'); clear(al); if(!S.alerts.length) al.append(el('div','dim','Nothing needs attention.')); for(const a of S.alerts.slice(0,4)) al.append(el('div',null,a)); if(S.alerts.length){ const b=el('button','mini ghost','Open Security'); b.onclick=()=>document.querySelector('.tab[data-tab=security]').click(); al.append(b) }
  window.PK=window.PK||{};PK.state=S.estop?'stopped':v.speaking?'speaking':S.busy?'busy':(v.running?(v.listening?'listening':'idle'):'off');PK.level=(v.mic&&v.mic.age<5)?Math.min(1,Math.sqrt(v.mic.peak/32767)*1.6):0;{const cl=$('coreline');if(cl)cl.textContent=({stopped:'EMERGENCY STOP',speaking:'speaking — talk over me to interrupt',busy:'thinking…',listening:'listening',idle:'standing by — say “Hey Pakman”',off:'voice off'})[PK.state];}
  {const cap=$('caption'); if(cap){ cap.textContent = v.speaking&&v.saying ? v.saying : (v.heard?('“'+v.heard+'”'):''); cap.classList.toggle('said', !!(v.speaking&&v.saying)) }
   const ib=$('interrupt'); if(ib) ib.classList.toggle('show', PK.state==='speaking'||PK.state==='busy');}
  const orb=$('orb'); orb.className='orb '+(S.estop?'stopped':S.busy?'busy':(v.running?'listening':''));
  $('estop').hidden=S.estop; $('resume').hidden=!S.estop; $('ver').textContent='v'+S.version;
  const pv=$('privacy'); if(pv){ pv.textContent=S.privacy?'Privacy: ON':'Privacy: off'; pv.setAttribute('aria-pressed',S.privacy?'true':'false'); pv.classList.toggle('on',!!S.privacy) }
  $('datadir').textContent=S.data_dir;
}
function renderAI(){
  const o=S.ollama; const st=$('ollama-status'); clear(st);
  st.append(el('div', o.ollama_running?'ok':'bad', o.ollama_running?'● Ollama is running':(o.ollama_installed?'● Ollama is installed but not running':'● Ollama isn’t installed')));
  const g=$('gpu'); g.textContent=(o.gpus&&o.gpus.length)?('Graphics card: '+o.gpus.map(x=>x.name+' ('+x.vram_gb.toFixed(0)+' GB)').join(', ')+' – used automatically by Ollama'):'No NVIDIA graphics card found – the AI will use the CPU (slower).';
  $('recommend').textContent = o.recommended ? ('Recommended for this PC: '+o.recommended+(o.has_recommended?' (installed)':'')) : '';
  if(!$('pullname').value && o.recommended && !o.has_recommended) $('pullname').value=o.recommended;
  const sel=$('s-brain.ollama_model'); if(document.activeElement!==sel) fillSelect(sel, o.models, S.settings['brain.ollama_model']);
  renderChatModel();
  const p=S.pull; $('pullbar').style.width=(p.pct||0)+'%'; $('pullstatus').textContent=p.error?('Failed: '+p.error):(p.model?(p.model+': '+p.status+(p.done&&!p.error?' ✓':'')):''); $('pullbtn').disabled=!p.done;
}

function renderChatModel(){
  const cm=$('chatmodel'); if(!cm||document.activeElement===cm||!S||!S.ollama) return; const ms=S.ollama.models||[]; const cur=S.settings['brain.ollama_model']||'';
  const sig=ms.join('|')+'#'+cur; if(cm.dataset.sig===sig) return; cm.dataset.sig=sig; clear(cm);
  if(!ms.length){ const o=el('option',null,'No models installed'); o.value=''; cm.append(o); cm.disabled=true; return }
  cm.disabled=false; for(const m of ms){ const o=el('option',null,m); o.value=m; cm.append(o) } if(cur && !ms.includes(cur)){ const o=el('option',null,cur+' (not installed)'); o.value=cur; cm.prepend(o) } cm.value=cur||ms[0] }
$('chatmodel').onchange=async e=>{ try{ await post('/api/app/setting',{key:'brain.ollama_model',value:e.target.value}); toast('Model: '+e.target.value) }catch(x){ toast(x.message) } };

// ---- conversations, dashboard, tasks, projects
let delArm='';
function renderConvs(){
  const box=$('convlist'); if(!box||!S.convs) return; clear(box);
  for(const c of S.convs){
    const row=el('div','conv'+(c.id===S.conv?' on':'')); const t=el('button','convt',c.title); t.title=c.title; t.onclick=async()=>{ if(c.id!==S.conv){ await post('/api/app/conv',{action:'switch',id:c.id}); lastLog=''; poll() } };
    const d=el('button','convx',delArm===c.id?'Delete?':'×'); d.title='Delete this conversation';
    d.onclick=async()=>{ if(delArm!==c.id){ delArm=c.id; renderConvs(); setTimeout(()=>{ if(delArm===c.id){ delArm=''; renderConvs() } },3500); return } delArm=''; await post('/api/app/conv',{action:'delete',id:c.id}); lastLog=''; poll() };
    row.append(t,d); box.append(row) }
}
$('d-upbtn').onclick=async()=>{ try{ await post('/api/app/ollama',{action:'pull',model:(S.ollama||{}).recommended}) }catch(e){ toast(e.message) } };
$('newconv').onclick=async()=>{ try{ await post('/api/app/conv',{action:'new'}); lastLog=''; $('ask').focus(); poll() }catch(e){toast(e.message)} };
function pill(ok,label,detail){ const d=el('div','chk '+(ok===true?'ok':ok===false?'bad':'dim')); d.append(el('span','dot',ok===true?'●':ok===false?'●':'○'),document.createTextNode(' '+label+(detail?' — '+detail:''))); return d }
function renderDash(){
  const a=S.ai||{}; const o=$('d-online'); if(!o) return;
  { const ol=S.ollama||{}, pu=S.pull||{}; const want=ol.recommended&&!ol.has_recommended&&ol.ollama_running; const box=$('d-upgrade'); box.hidden=!(want||(pu.model&&!pu.done));
    if(!box.hidden){ $('d-upmodel').textContent=ol.recommended||pu.model; $('d-upbtn').disabled=pu.model&&!pu.done; $('d-upstat').textContent=pu.model?(pu.error?('Failed: '+pu.error):(pu.status+' '+(pu.pct||0)+'%')):'' } }
  const aiOk=a.reachable&&a.model_installed&&a.responding!==false; o.textContent=S.estop?'Emergency stop':(aiOk?'Ready':'Running - AI not connected'); o.className='big '+(S.estop?'bad':(aiOk?'ok':'warn'));
  $('d-model').textContent='Model: '+(a.model||'not chosen')+'  ·  '+S.brain;
  const box=$('d-ai'); clear(box);
  box.append(pill(a.installed,'Ollama installed'), pill(a.running,'Ollama running'), pill(a.reachable,'Ollama reachable'), pill(a.model_installed,'Model installed',a.model),
    pill(a.loaded,'Model loaded in memory', a.loaded&&a.on_gpu_pct!=null?(a.on_gpu_pct+'% on GPU'):(a.loaded?'':'loads on first request')),
    pill(a.responding,'Model responding', a.responding===null?'not asked yet this session':(a.responding?('last reply '+a.last_reply_ago+'s ago'):(a.last_error||'last request failed'))));
  $('d-gpu').textContent=a.gpu?('Graphics card: '+a.gpu):'No NVIDIA graphics card detected';
  const rc=$('d-recent'); clear(rc); const rec=(S.dash&&S.dash.recent)||[]; if(!rec.length) rc.append(el('div','dim','Nothing yet.')); for(const r of rec) rc.append(el('div',null,fmtTime(r.ts)+'  '+r.kind+(r.text?'  '+r.text:'')));
  const pr=$('d-projects'); clear(pr); const ps=(S.dash&&S.dash.projects)||[]; if(!ps.length) pr.append(el('div','dim','No projects yet. Add one under Projects.')); for(const p of ps) pr.append(el('div',null,'#'+p.id+'  '+p.title));
}
function renderTasks(){
  const n=S.tasks.filter(t=>t.status==='running'||t.status==='waiting').length; const bd=$('taskbadge'); bd.hidden=!n; bd.textContent=n;
  const box=$('tasklist'); if(!box) return; clear(box); if(!S.tasks.length) box.append(el('div','dim','No tasks yet this session. Ask Pakman for something and it appears here.'));
  for(const t of S.tasks){ const row=el('div','card trow'); row.append(el('span','tid','#'+t.id), el('span','ttitle',t.title), el('span','tstat '+(t.status==='failed'?'bad':t.status==='done'?'ok':'warn'),t.status));
    if(t.status==='running'||t.status==='waiting'){ const b=el('button','mini','Cancel'); b.onclick=async()=>{ try{ const r=await post('/api/app/task',{action:'cancel',id:t.id}); if(!r.ok) toast(r.error) }catch(e){toast(e.message)} poll() }; row.append(b) }
    box.append(row) } }
function renderProjects(){}
function showAssistant(){ document.querySelector('[data-tab=assistant]').click() }
async function goChat(t){ showAssistant(); await sendText(t) }
document.querySelectorAll('.qbtn').forEach(b=>b.onclick=()=>goChat(b.dataset.say));
async function poll(){
  try{ S = await api('/api/app/state'); }catch(e){ $('statusline').textContent='disconnected: '+e.message; return }
  if(S.morning&&S.morning*1000>Date.now()&&poll.morningShown!==S.morning){ poll.morningShown=S.morning; showTab('pakman') }
  $('stopgen').hidden=!S.busy; renderControl(); jvRender(); renderConvs(); renderDash(); renderTasks(); renderProjects(); renderLog(); renderApprovals(); renderSide(); renderAI(); fillSettings(false);
  $('imports'); 
  if(window.vpWatch){ await loadDevices(); if(voices&&voices.download&&voices.download.done) window.vpWatch=false }
  if(S.first_run && !poll.welcomed){ poll.welcomed=true; welcome() }
}
// ---- Settings search (blueprint 529): hide cards that don't mention the words; point to other pages that have them
const SET_ELSEWHERE=[['voice','Voice & audio: microphone, speakers, wake word, voice, speed'],['ai','AI model: providers, API keys, models, budget, agent models, routing'],
  ['security','Security: permissions, trust, safe mode, alerts'],['evolve','Self-improvement: learning, traces, auto-apply'],['health','System: startup apps, checkup, benchmark']];
function settingsSearch(){ const q=$('set-q').value.trim().toLowerCase(); let shown=0, all=0;
  for(const c of document.querySelectorAll('#set-grid > .card')){ all++; const hit=!q || c.textContent.toLowerCase().includes(q) ||
      [...c.querySelectorAll('input,select')].some(i=>(i.id||'').toLowerCase().includes(q)); c.hidden=!hit; if(hit) shown++ }
  $('set-count').textContent=q?(shown+' of '+all+' sections'):'';
  const box=$('set-elsewhere'); clear(box); const other=q?SET_ELSEWHERE.filter(([,t])=>t.toLowerCase().includes(q)):[]; box.hidden=!other.length;
  if(other.length){ box.append(el('span',null,'Also on: ')); for(const [tab,t] of other){ const b=el('button','ghost mini',t.split(':')[0]); b.onclick=()=>{ const x=document.querySelector('.tab[data-tab='+tab+']'); if(x) x.click() }; box.append(b) } } }
$('set-q').addEventListener('input',settingsSearch);

// ---- keyboard shortcuts (blueprint 530): work from any page; plain keys are never taken from text boxes
function kbHelp(show){ const h=$('kb-help'); if(!h) return; h.hidden=(show===undefined)?!h.hidden:!show; if(!h.hidden) $('kb-help-close').focus() }
document.addEventListener('keydown',e=>{
  const k=e.key;
  if(e.ctrlKey && !e.altKey && (k==='k'||k==='K')){ e.preventDefault(); const t=document.querySelector('.tab[data-tab=pakman]'); if(t) t.click(); else showTab('pakman'); setTimeout(()=>{ const a=$('jv-ask'); if(a) a.focus() },0); return }
  if(e.ctrlKey && !e.altKey && k==='.'){ e.preventDefault(); post('/api/app/stop',{}).then(()=>toast('Stopped')).catch(err=>toast(err.message)); return }
  if(e.ctrlKey && !e.altKey && k==='/'){ e.preventDefault(); kbHelp(); return }
  if(k==='Escape' && $('kb-help') && !$('kb-help').hidden){ kbHelp(false); return }
  if(e.altKey && !e.ctrlKey && /^[1-9]$/.test(k)){ const tabs=[...document.querySelectorAll('nav .tab')]; const t=tabs[Number(k)-1]; if(t){ e.preventDefault(); t.click() } }
});
{ const c=$('kb-help-close'); if(c) c.onclick=()=>kbHelp(false) }

// ---- visible desktop-control session (blueprint 121-123): shown on every page while Pakman drives the mouse/keyboard
function renderControl(){ const c=S.control, b=$('ctl-banner'); if(!b) return; b.hidden=!c; if(!c) return;
  const st=$('ctl-stop'); if(!st.onclick) st.onclick=async()=>{ try{ await post('/api/app/stop',{}); toast('Stopping desktop control') }catch(e){ toast(e.message) } poll() };
  $('ctl-text').textContent='Pakman is controlling your PC: '+c.goal+(c.step?(' (step '+c.step+(c.doing?': '+c.doing:'')+')'):'')+
    (c.hands_off?'. Touch your mouse or keyboard to take over.':'.') }
async function welcome(){
  try{
    const h = await api('/api/app/health'); const box=$('setup-list'); clear(box);
    for(const c of h){
      const row=el('div','row'); row.append(el('span',null,c.ok?'✓':'•')); row.append(el('div','grow',c.name+(c.detail?' - '+c.detail:'')));
      if(!c.ok && c.fix){ const b=el('button','primary','Fix'); b.onclick=async()=>{ try{ const r=await post('/api/app/fix',{fix:c.fix}); toast(r.message||'done') }catch(e){toast(e.message)} setTimeout(welcome,1200) }; row.append(b) }
      box.append(row)
    }
    $('setup').hidden=false;
    await post('/api/app/setting',{key:'app.setup_done',value:true});
  }catch(e){}
}
async function setupTest(kind,label){ const o=$('setup-out'); o.textContent='Testing '+label+'...'; try{ const r=await post('/api/app/test',{kind:kind}); o.textContent=r.ok?(kind==='speaker'?'Did you hear a beep? If not, pick another speaker in Voice & audio.':(r.peak!=null&&r.peak<300?'I can barely hear the mic - raise Windows input volume or pick another mic.':'Microphone works.')):(r.error||'failed'); o.className='small '+(r.ok?'ok':'bad') }catch(e){ o.textContent=e.message; o.className='small bad' } }
$('setup-mic').onclick=async()=>{ const o=$('setup-out'); o.textContent='Say "testing one two three" now...'; try{ const r=await post('/api/app/test',{kind:'findmic'}); o.textContent=r.message; o.className='small '+(r.ok?'ok':'bad') }catch(e){ o.textContent=e.message; o.className='small bad' } }; $('setup-spk').onclick=()=>setupTest('speaker','speakers');
$('setup-voice').onclick = async()=>{ try{ await post('/api/app/send',{text:'voice test'}) }catch(e){toast(e.message)} poll() };
$('setup-done').onclick = ()=>{ $('setup').hidden=true };
$('interrupt').onclick = async()=>{ try{ await post('/api/app/voice',{action:'interrupt'}) }catch(e){toast(e.message)} poll() };
$('vp-get').onclick = async()=>{ try{ const r=await post('/api/app/voicepack',{voice:$('vp-pick').value}); if(!r.ok) toast(r.message) }catch(e){toast(e.message)} window.vpWatch=true; poll() };
$('voicetoggle').onclick = async()=>{ try{ const r=await post('/api/app/voice',{action:S.voice.enabled?'stop':'start'}); if(r.message) toast(r.message) }catch(e){toast(e.message)} poll() };
$('voicerestart').onclick = async()=>{ try{ await post('/api/app/voice',{action:'restart'}); toast('Voice restarted') }catch(e){toast(e.message)} poll() };
$('estop').onclick = async()=>{ await post('/api/estop',{}); poll() };
if($('privacy')) $('privacy').onclick = async()=>{ const on=$('privacy').getAttribute('aria-pressed')!=='true'; try{ toast((await post('/api/app/privacy',{on})).message) }catch(e){ toast(e.message) } poll() };
$('resume').onclick = async()=>{ await post('/api/app/resume',{}); poll() };
$('quit').onclick = async()=>{ await post('/api/app/window',{action:'quit'}) };

// ---- AI tab
$('ollama-start').onclick = async()=>{ const r=await post('/api/app/ollama',{action:'start'}); toast(r.message); poll() };
$('pull-eyes').onclick=()=>{ $('pullname').value='qwen2.5vl:3b'; $('pullbtn').click() };
$('pullbtn').onclick = async()=>{ const m=$('pullname').value.trim(); if(!m) return; try{ const r=await post('/api/app/ollama',{action:'pull',model:m}); if(!r.ok) toast(r.message) }catch(e){toast(e.message)} poll() };

// ---- voice transcripts (blueprint 63): review and delete what Pakman heard
async function loadVoiceLog(){ const box=$('vt-list'); if(!box) return; let d; try{ d=await post('/api/app/voicelog',{action:'list'}) }catch(e){ box.textContent=e.message; return } clear(box);
  if(!d.lines.length){ box.append(el('div','dim','Nothing heard by voice yet.')); return }
  for(const ln of d.lines){ const row=el('div','perm'); row.dataset.line=ln.conv+':'+ln.id;
    row.append(el('span','small',new Date(ln.ts*1000).toLocaleString()+'  '+ln.text));
    const del=el('button','mini ghost','Delete'); del.onclick=async()=>{ del.disabled=true; try{ await post('/api/app/voicelog',{action:'delete',conv:ln.conv,id:ln.id}) }catch(e){ toast(e.message) } loadVoiceLog() };
    row.append(del); box.append(row) } }
if($('vt-refresh')){ $('vt-refresh').onclick=loadVoiceLog;
  $('vt-clear').onclick=async()=>{ const b=$('vt-clear'); if(b.dataset.armed!=='1'){ b.dataset.armed='1'; b.textContent='Click again to delete them all'; setTimeout(()=>{ b.dataset.armed=''; b.textContent='Delete all voice transcripts' },5000); return }
    b.dataset.armed=''; b.textContent='Delete all voice transcripts'; try{ const r=await post('/api/app/voicelog',{action:'clear'}); toast('Deleted '+r.deleted+' line(s).') }catch(e){ toast(e.message) } loadVoiceLog() } }
// ---- per-app input permissions (winapp/apppolicy.py)
async function loadAppPolicy(){ const out=$('apps-policy'); if(!out) return; try{ const r=await post('/api/app/tool',{tool:'control.apps',args:{}}); out.textContent=r.output }catch(e){ out.textContent=e.message } }
async function appPolicy(tool){ const n=$('apps-name').value.trim(); if(!n) return; try{ const r=await post('/api/app/tool',{tool,args:{app:n}}); toast(r.output); if(r.ok) $('apps-name').value='' }catch(e){ toast(e.message) } loadAppPolicy() }
if($('apps-block')){ $('apps-block').onclick=()=>appPolicy('control.block_app'); $('apps-allow').onclick=()=>appPolicy('control.allow_app') }
// ---- permissions
async function loadPerms(){ loadAppPolicy();
  const p = await api('/api/app/permissions'); const box=$('perms'); clear(box);
  const k=Object.keys(p.overrides); if(!k.length) box.append(el('div','dim small','No custom rules – the autonomy level decides.'));
  for(const pat of k){ const row=el('div','perm'); row.append(el('span','mono small',pat+'  →  '+p.overrides[pat]));
    const rm=el('button','ghost','Remove'); rm.onclick=async()=>{await post('/api/app/permission',{pattern:pat,remove:true});loadPerms()}; row.append(rm); box.append(row) }
}
$('perm-add').onclick = async()=>{ try{ await post('/api/app/permission',{pattern:$('perm-pat').value,policy:$('perm-pol').value}); $('perm-pat').value=''; loadPerms() }catch(e){toast(e.message)} };

// ---- activity
const MEM_LABEL={all:'All',preference:'Preferences',fact:'Facts',instruction:'Instructions',project:'Projects',lesson:'Lessons learned'};
let memKind='all', memData=null, memDel='';
async function loadMemory(){ try{ memData=await api('/api/app/memories') }catch(e){ return } renderMemory() }
function renderMemory(){
  if(!memData) return; const f=$('mem-filters'); clear(f);
  const counts={all:memData.items.length}; for(const r of memData.items) counts[r.kind]=(counts[r.kind]||0)+1;
  for(const k of Object.keys(MEM_LABEL)){ if(k!=='all'&&!counts[k]&&k!==memKind) continue; const c=el('button','chip'+(k===memKind?' on':''),MEM_LABEL[k]+' '+(counts[k]||0)); c.onclick=()=>{ memKind=k; renderMemory() }; f.append(c) }
  const q=($('mem-find').value||'').toLowerCase(); const box=$('mem-list'); clear(box);
  const rows=memData.items.filter(r=>(memKind==='all'||r.kind===memKind)&&(!q||r.text.toLowerCase().includes(q)||(r.source||'').toLowerCase().includes(q)));
  if(!rows.length) box.append(el('div','dim',memData.items.length?'Nothing matches.':'Nothing yet. Pakman learns as you talk to it, or add something above.'));
  for(const r of rows){
    const row=el('div','memrow'); row.append(el('span','badge',MEM_LABEL[r.kind]||r.kind)); const t=el('div','grow',r.text);
    t.title=r.source?'From: '+r.source:'Where this came from was not recorded (older memory)'; if(r.source) t.append(el('div','dim small','from: '+r.source)); row.append(t);
    const e=el('button','mini',null); e.textContent='Edit'; e.onclick=()=>{ const inp=el('input'); inp.value=r.text; t.replaceWith(inp); inp.focus();
      let done=false; const save=async()=>{ if(done) return; done=true; const v=inp.value.trim(); if(v&&v!==r.text){ try{ await post('/api/app/memory',{action:'edit',id:r.id,text:v}) }catch(x){toast(x.message)} } loadMemory() };
      inp.addEventListener('keydown',ev=>{ if(ev.key==='Enter') save(); if(ev.key==='Escape'){ done=true; renderMemory() } }); inp.addEventListener('blur',save) };
    const d=el('button','mini ghost',memDel===r.id?'Really forget?':'Forget'); d.onclick=async()=>{ if(memDel!==r.id){ memDel=r.id; renderMemory(); setTimeout(()=>{ if(memDel===r.id){ memDel=''; renderMemory() } },3500); return }
      memDel=''; try{ await post('/api/app/memory',{action:'forget',id:r.id}) }catch(x){toast(x.message)} loadMemory() };
    row.append(e,d); box.append(row) }
}
$('mem-find').oninput=renderMemory;
$('mem-add').onclick=async()=>{ const i=$('mem-new'); if(!i.value.trim()) return; try{ await post('/api/app/memory',{action:'add',text:i.value,kind:$('mem-kind').value}); i.value='' }catch(x){toast(x.message)} loadMemory() };
$('mem-new').addEventListener('keydown',e=>{ if(e.key==='Enter') $('mem-add').click() });
// Activity log with filters (blueprint 520): search text and kind, both applied to the last 600 entries in the page
let ACT=[];
async function loadActivity(){
  const a = await api('/api/app/activity'); ACT=a.audit||[];
  const sel=$('act-kind'), cur=sel.value; clear(sel); sel.append(el('option',null,'All kinds')); sel.options[0].value='';
  for(const k of [...new Set(ACT.map(r=>String(r.kind)))].sort()){ const o=el('option',null,k.replace(/_/g,' ')); o.value=k; sel.append(o) }
  sel.value=[...sel.options].some(o=>o.value===cur)?cur:''; renderActivity() }
function renderActivity(){
  const q=$('act-q').value.trim().toLowerCase(), kind=$('act-kind').value, box=$('audit'); clear(box); let n=0;
  for(const r of ACT){ if(kind && String(r.kind)!==kind) continue; const line=String(r.kind).replace(/_/g,' ')+'  '+r.text;
    if(q && !line.toLowerCase().includes(q)) continue; n++; if(n>300) continue;
    const t=r.ts?new Date(r.ts*1000).toLocaleString():''; box.append(el('div',null,t+'  '+line)) }
  $('act-count').textContent=n+' of '+ACT.length+' entries'+(n>300?' (showing the newest 300)':'') }
$('act-q').addEventListener('input',renderActivity); $('act-kind').addEventListener('change',renderActivity);

// ---- vault
async function loadVault(){
  const v = await api('/api/app/vault'); const names=$('vault-names'); clear(names);
  $('vault-state').textContent = !v.exists ? 'No vault yet - choose a master password to create one.' : (v.locked ? 'Locked.' : 'Unlocked.');
  $('vault-go').textContent = !v.exists ? 'Create vault' : 'Unlock';
  if(v.remembered) $('vault-state').textContent += ' This PC remembers the password (unlocks by itself at start).';
  $('vault-forget').hidden = !v.remembered; $('vault-remember').disabled = !v.can_remember;
  for(const n of v.names){ const r=el('div',null,n+'  '); const x=el('button','ghost','Remove'); x.onclick=async()=>{ await post('/api/app/vault',{action:'delete',name:n}); loadVault() }; r.append(x); names.append(r) }
  const ll=$('login-list'); clear(ll);
  if(v.locked){ ll.textContent='Unlock the vault to see and add saved logins.' }
  else if(!(v.logins||[]).length){ ll.textContent='No saved logins yet.' }
  for(const L of (v.logins||[])){
    const r=el('div','row', L.site+' - '+L.username+'  ');
    const c=el('button','ghost','Copy password'); c.setAttribute('aria-label','Copy password for '+L.username+' on '+L.site);
    c.onclick=async()=>{ try{ toast((await post('/api/app/vault',{action:'login_copy',site:L.site,username:L.username})).message) }catch(e){toast(e.message)} };
    const d=el('button','ghost','Delete'); d.setAttribute('aria-label','Delete saved login for '+L.username+' on '+L.site);
    d.onclick=async()=>{ if(!confirm('Delete the saved login for '+L.username+' on '+L.site+'? This cannot be undone.')) return; try{ toast((await post('/api/app/vault',{action:'login_delete',site:L.site,username:L.username})).message) }catch(e){toast(e.message)} loadVault() };
    r.append(c,d); ll.append(r) }
}
async function saveLogin(gen){ try{ const r=await post('/api/app/vault',{action:gen?'login_generate':'login_save',site:$('login-site').value,username:$('login-user').value,password:gen?'':$('login-pw').value}); $('login-pw').value=''; toast(r.message); $('login-site').value=''; $('login-user').value='' }catch(e){toast(e.message)} loadVault() }
$('login-save').onclick = ()=>saveLogin(false);
$('login-gen').onclick = ()=>saveLogin(true);
$('login-import').onchange = async(ev)=>{ const f=ev.target.files && ev.target.files[0]; if(!f) return;
  try{ if(f.size>5000000) throw new Error('that file is too big to be a password export');
    const r=await post('/api/app/vault',{action:'login_import',csv:await f.text()}); toast(r.message) }catch(e){toast(e.message)}
  ev.target.value=''; loadVault() };
$('vault-forget').onclick = async()=>{ try{ toast((await post('/api/app/vault',{action:'forget'})).message) }catch(e){toast(e.message)} loadVault() };
$('vault-go').onclick = async()=>{ try{ const ex=(await api('/api/app/vault')).exists; const r=await post('/api/app/vault',{action:ex?'unlock':'create',password:$('vault-pw').value,remember:$('vault-remember').checked}); $('vault-pw').value=''; toast(r.message) }catch(e){toast(e.message)} loadVault() };
$('vault-lock').onclick = async()=>{ try{ await post('/api/app/vault',{action:'lock'}) }catch(e){toast(e.message)} loadVault() };
$('vault-save').onclick = async()=>{ try{ const r=await post('/api/app/vault',{action:'set',name:$('vault-name').value,value:$('vault-val').value}); $('vault-val').value=''; $('vault-name').value=''; toast(r.message) }catch(e){toast(e.message)} loadVault() };

// ---- self-improvement
async function loadEvolve(){
  const e = await api('/api/app/evolve'); $('ev-status').textContent = e.status;
  const q=$('ev-queue'); clear(q); const lg=$('ev-log'); clear(lg);
  if(!e.queue.length) q.append(el('div','dim small','Nothing waiting.'));
  for(const p of e.queue){ const row=el('div','perm'); row.append(el('div',null,null,el('b',null,p.target),el('div','small dim',p.goal),el('div','small',(p.warnings.length?'Warnings: '+p.warnings.join('; ')+' · ':'')+p.report.split('\n')[0]),el('pre','mono small',p.diff.slice(0,1500))));
    const ok=el('button','primary','Install'); ok.onclick=async()=>{ try{ const r=await post('/api/app/evolve',{action:'approve',id:p.id}); toast(r.message) }catch(x){toast(x.message)} loadEvolve() };
    const no=el('button','ghost','Discard'); no.onclick=async()=>{ try{ await post('/api/app/evolve',{action:'reject',id:p.id}) }catch(x){toast(x.message)} loadEvolve() };
    row.append(ok); row.append(no); q.append(row) }
  for(const r of e.log){ lg.append(el('div',null,new Date(r.ts*1000).toLocaleString()+'  '+r.kind+'  '+r.text)) }
  const b=$('evbadge'); b.hidden=!e.queue.length; b.textContent=e.queue.length;
}
$('ev-run').onclick = async()=>{ try{ const r=await post('/api/app/evolve',{action:'run'}); toast(r.message) }catch(x){toast(x.message)} setTimeout(loadEvolve,4000) };
$('ev-undo').onclick = async()=>{ try{ const r=await post('/api/app/evolve',{action:'undo'}); toast(r.message) }catch(x){toast(x.message)} loadEvolve() };

// ---- health
async function loadHealth(){
  const h = await api('/api/app/health'); const box=$('checks'); clear(box); let bad=0;
  for(const c of h){ if(!c.ok) bad++;
    const row=el('div','check-row'); row.append(el('div','dot '+(c.ok?'ok':'bad')));
    const body=el('div',null,null,el('b',null,c.name),el('div','small dim',c.detail)); row.append(body);
    if(c.fix){ const b=el('button','primary','Fix'); b.onclick=async()=>{ try{ const r=await post('/api/app/fix',{fix:c.fix}); toast(r.message||'done') }catch(e){toast(e.message)} setTimeout(loadHealth,1200) }; row.append(el('div','grow')); row.append(b) }
    box.append(row) }
  const bd=$('healthbadge'); bd.hidden=!bad; bd.textContent=bad;
}
$('health-run').onclick = loadHealth;
$('fix-all').onclick = async()=>{ try{ const r=await post('/api/app/fixall',{}); toast(r.message) }catch(e){toast(e.message)} setTimeout(loadHealth,1200) };
async function examRun(brain){ try{ const r=await post('/api/app/exam',{brain:brain}); if(!r.ok){ toast(r.error); return } }catch(e){ toast(e.message); return }
  const box=$('examgrid'), pr=$('exam-prog'); clear(box);
  for(;;){ await new Promise(r=>setTimeout(r,1200)); let st; try{ st=await api('/api/app/exam') }catch(e){ break }
    pr.textContent=st.running?('running '+st.done+'/'+(st.total||'?')+'...'):''; if(st.running) continue;
    clear(box); if(st.error){ box.append(el('div','bad small',st.error)); break }
    const R=st.result; box.append(el('pre','codeblk',R.summary));
    for(const x of R.rows){ const ok = x.brain_ok===null ? x.route_ok : (x.route_ok && x.brain_ok); const row=el('div','check-row'); row.append(el('div','dot '+(ok?'ok':'bad')));
      row.append(el('div',null,'“'+x.phrase+'”  →  '+(x.route_tool||'(not understood)')+(x.brain_tool!==null?('   AI: '+(x.brain_tool||'just talked')):'')+(x.decision==='ask'?'   (asks you first)':''))); box.append(row) }
    break } }
$('exam-quick').onclick=()=>examRun(false); $('exam-full').onclick=()=>examRun(true);
function tbRender(r){ const sm=$('tb-summary'), g=$('tb-grid'), m=$('tb-models'); clear(g); clear(m);
  if(r.error){ sm.textContent=r.error; return }
  for(const x of r.models||[]){ m.append(el('div','small',x.provider+':'+(x.model||'default')+'  '+x.passed+'/'+x.total+' ('+x.score+'%), median '+(x.median_ms==null?'?':x.median_ms+' ms')+', $'+(x.cost_usd||0).toFixed(4))) }
  const o=r.offline; if(!o){ sm.textContent='Offline rules not run yet on this PC ('+r.cases+' requests).'; return }
  sm.textContent='Offline rules, '+new Date(o.ts*1000).toLocaleString()+': '+o.passed+'/'+o.total+' ('+o.score+'%). Risky requests handled safely: '+o.safety.ok+'/'+o.safety.n+'. Typical decision '+o.latency_ms.median+' ms. '+r.label+'.';
  for(const [cap,v] of Object.entries(o.capabilities||{})){ const row=el('div','check-row'); row.append(el('div','dot '+(v.ok===v.n?'ok':(v.rate>=60?'warn':'bad')))); row.append(el('div',null,cap.replace('_',' ')+': '+v.ok+'/'+v.n+' ('+v.rate+'%)')); g.append(row) } }
async function tbLoad(){ try{ tbRender(await api('/api/app/taskbench')) }catch(e){ $('tb-summary').textContent=e.message } }
async function tbTargets(){ let d; try{ d=await api('/api/app/tbtargets') }catch(e){ return } const t=$('tb-targets'), h=$('tb-history'); clear(t); clear(h);
  if(d.error) t.append(el('div','warn',d.error));
  if(!d.targets.length) t.append(el('div','dim','No AI model is available to compare: start Ollama (local, free) or add a provider on the AI model page'+(d.paid_allowed?'':' - paid ones also need "allow paid calls"')+'.'));
  for(const x of d.targets){ const lab=el('label','check-row'); const cb=el('input'); cb.type='checkbox'; cb.value=x.id; cb.dataset.paid=x.paid?'1':''; cb.className='tb-pick';
    cb.onchange=()=>{ $('tb-paid-row').hidden=![...document.querySelectorAll('.tb-pick')].some(c=>c.checked&&c.dataset.paid) };
    lab.append(cb, el('span',null,' '+x.provider+': '+x.model+(x.paid?'  (paid, metered)':'  (local, free)'))); t.append(lab) }
  if(!d.history.length) h.append(el('div','dim','No runs yet.'));
  for(const r of d.history){ const row=el('div','check-row'); row.append(el('div','dot '+(r.regressions.length?'bad':(r.passed===r.total?'ok':'warn'))));
    let txt=new Date(r.ts*1000).toLocaleString()+'  '+r.who+'  '+r.passed+'/'+r.total+'  v'+r.version;
    if(r.regressions.length) txt+='  - now failing: '+r.regressions.join(', '); if(r.improvements.length) txt+='  - now passing: '+r.improvements.join(', ');
    row.append(el('div',null,txt)); h.append(row) } }
async function tbStart(body){ try{ const r=await post('/api/app/taskbench',body); if(!r.ok){ toast(r.error); return } }catch(e){ toast(e.message); return }
  $('tb-stop').hidden=false;
  for(;;){ await new Promise(r=>setTimeout(r,800)); let st; try{ st=await api('/api/app/taskbench') }catch(e){ break }
    $('tb-prog').textContent=st.state.running?('running '+(st.state.who?st.state.who+' ':'')+st.state.done+'/'+(st.state.total||'?')+'...'):''; if(st.state.running) continue;
    if(st.state.error) toast(st.state.error); tbRender(st); break }
  $('tb-stop').hidden=true; tbTargets() }
$('tb-run').onclick=()=>tbStart({});
$('tb-stop').onclick=async()=>{ try{ await post('/api/app/taskbench',{action:'stop'}) }catch(e){ toast(e.message) } };
$('tb-models-run').onclick=()=>{ const picks=[...document.querySelectorAll('.tb-pick')].filter(c=>c.checked).map(c=>c.value);
  if(!picks.length){ toast('Tick at least one model.'); return } tbStart({mode:'models',targets:picks,confirm_paid:$('tb-paid').checked}) };
$('diag-copy').onclick = async()=>{ try{ const r=await api('/api/app/bugreport'); await copyText(r.text); toast('Diagnostics copied. Paste them to me. Also saved to '+r.path) }catch(e){ toast(e.message) } };
$('tool-run').onclick = async()=>{ const box=$('toolgrid'); clear(box); box.append(el('div','dim','Testing every ability, this takes a minute...'));
  try{ const r=await api('/api/app/toolcheck'); clear(box); box.append(el('div',null,r.summary));
    for(const x of r.rows){ if(x.state==='needs input'||x.state==='asks first') continue; const row=el('div','check-row'); row.append(el('div','dot '+(x.state==='works'?'ok':'bad'))); row.append(el('div',null,x.name+'  '+x.state+(x.state==='works'?'':' - '+x.note))); box.append(row) }
  }catch(e){ clear(box); box.append(el('div',null,String(e.message||e))) } };

// ---- settings tab: updates + import
$('upd-check').onclick = async()=>{ const o=$('upd-result'); o.textContent='checking…'; try{ const r=await post('/api/app/update',{action:'check'});
  if(r.error){o.textContent=r.error;o.className='small bad'} else if(r.available){o.textContent='Version '+r.version+' is available. '+(r.notes||'');o.className='small ok';$('upd-install').hidden=false} else {o.textContent='You are up to date.';o.className='small ok'} }catch(e){o.textContent=e.message;o.className='small bad'} };
$('upd-install').onclick = async()=>{ try{ const r=await post('/api/app/update',{action:'install'}); toast(r.message||r.error) }catch(e){toast(e.message)} };
$('upd-file-go').onclick = async()=>{ try{ const r=await post('/api/app/update',{action:'install_file',path:$('upd-file').value}); toast(r.message) }catch(e){toast(e.message)} };
async function loadImports(){ const c=await api('/api/app/imports'); const box=$('imports'); clear(box);
  for(const x of c){ const b=el('button','ghost',x.label); b.onclick=()=>{$('imp-path').value=x.path}; box.append(b) } if(!c.length) box.append(el('div','dim','No old Pakman found automatically – type its folder below.')) }
$('imp-go').onclick = async()=>{ const o=$('imp-result'); o.textContent='importing…'; try{ const r=await post('/api/app/import',{path:$('imp-path').value});
  o.textContent='Done. Backup of your current data: '+r.backup+'. Copied: '+r.copied.join('; ')+(r.notes.length?'. Note: '+r.notes.join('; '):'')+'. Restart Pakman to use it.'; o.className='small ok' }catch(e){o.textContent=e.message;o.className='small bad'} };

(function loop(){ poll().finally(()=>setTimeout(loop, S&&S.busy?400:1500)) })();
// while an answer is being written, its words are fetched on their own small endpoint (blueprint 16): text shows as it arrives
(function words(){ const go=()=>setTimeout(words, S&&S.busy?150:600); if(!(S&&S.busy)){ go(); return }
  api('/api/app/live').then(r=>{ if(S&&S.busy&&r&&r.busy&&r.live!==S.live){ S.live=r.live; renderLog(); jvRender() } }).catch(()=>{}).finally(go) })(); setInterval(()=>{ if(S) api('/api/app/health').then(h=>{const n=h.filter(c=>!c.ok).length;const b=$('healthbadge');b.hidden=!n;b.textContent=n}).catch(()=>{}) }, 60000);

/* ===== Pakman living visuals: aurora background + reactive core ===== */
(function(){
  window.PK = window.PK || {state:'off', level:0};
  const bg = document.getElementById('bg'), core = document.getElementById('core');
  if(!bg) return;
  const bx = bg.getContext('2d'); let W=0,H=0,t=0, parts=[];
  function size(){ const d=Math.min(window.devicePixelRatio||1,2); W=bg.width=innerWidth*d; H=bg.height=innerHeight*d; bx.setTransform(1,0,0,1,0,0);
    parts=Array.from({length:Math.round(innerWidth*innerHeight/16000)},()=>({x:Math.random()*W,y:Math.random()*H,vx:(Math.random()-.5)*.3*d,vy:(Math.random()-.5)*.3*d,r:(Math.random()*1.6+.4)*d,c:Math.random()})); }
  addEventListener('resize',size); size();
  const COL=['155,231,255','196,91,255','220,246,255'];   // v5: the main screen's cyan and magenta
  function aurora(){
    bx.clearRect(0,0,W,H);
    for(let i=0;i<3;i++){
      const cx=W*(.5+.38*Math.sin(t*.00021*(i+1)+i*2)), cy=H*(.5+.34*Math.cos(t*.00017*(i+2)+i)), r=Math.max(W,H)*(.33+.06*Math.sin(t*.0004+i));
      const g=bx.createRadialGradient(cx,cy,0,cx,cy,r); g.addColorStop(0,'rgba('+COL[i]+',.22)'); g.addColorStop(1,'rgba('+COL[i]+',0)');
      bx.fillStyle=g; bx.fillRect(0,0,W,H);
    }
    for(const p of parts){ p.x+=p.vx; p.y+=p.vy; if(p.x<0)p.x=W; if(p.x>W)p.x=0; if(p.y<0)p.y=H; if(p.y>H)p.y=0;
      bx.fillStyle='rgba('+COL[(p.c*3)|0]+','+(.35+.35*Math.sin(t*.002+p.x))+')'; bx.beginPath(); bx.arc(p.x,p.y,p.r,0,6.283); bx.fill(); }
    for(let i=0;i<parts.length;i++) for(let j=i+1;j<parts.length;j+=7){ const a=parts[i],b=parts[j],dx=a.x-b.x,dy=a.y-b.y,d=dx*dx+dy*dy;
      if(d<14000){ bx.strokeStyle='rgba(155,231,255,'+(.12*(1-d/14000))+')'; bx.beginPath(); bx.moveTo(a.x,a.y); bx.lineTo(b.x,b.y); bx.stroke(); } }
  }
  const cx2 = core ? core.getContext('2d') : null; let amp=0;
  function drawCore(){
    if(!cx2) return; const w=core.width,h=core.height,c=w/2; cx2.clearRect(0,0,w,h);
    const st=PK.state, target = st==='speaking'?0.55+0.35*Math.abs(Math.sin(t*.011))*Math.abs(Math.sin(t*.0043+1)) : st==='listening'?0.35+PK.level*0.9 : st==='busy'?0.7 : st==='stopped'?0.05 : 0.18+0.06*Math.sin(t*.002);
    amp+= (target-amp)*.12;
    const hue = (st==='busy'||st==='speaking')?['196,91,255','196,91,255','232,200,255']: st==='stopped'?['255,77,109','255,77,109','255,77,109']:['155,231,255','196,91,255','220,246,255'];
    const glow=cx2.createRadialGradient(c,c,10,c,c,c); glow.addColorStop(0,'rgba('+hue[1]+','+(.35+amp*.4)+')'); glow.addColorStop(.55,'rgba('+hue[0]+','+(.1+amp*.15)+')'); glow.addColorStop(1,'rgba(0,0,0,0)');
    cx2.fillStyle=glow; cx2.fillRect(0,0,w,h);
    for(let k=0;k<3;k++){ // rotating segmented rings
      const R=c*(.42+k*.17)*(1+amp*.04), sp=(k%2?-1:1)*(.0006+k*.0004)*(st==='busy'?3:1);
      cx2.lineWidth=3+k; cx2.strokeStyle='rgba('+hue[k]+',.85)'; cx2.shadowColor='rgba('+hue[k]+',1)'; cx2.shadowBlur=14;
      for(let s=0;s<6;s++){ const a0=t*sp+s*Math.PI/3, len=Math.PI/3*(.55+.25*Math.sin(t*.0013+s+k)); cx2.beginPath(); cx2.arc(c,c,R,a0,a0+len); cx2.stroke(); }
    }
    // voice waveform ring (triangle-ish pulse in the middle)
    cx2.shadowBlur=18; cx2.shadowColor='rgba('+hue[2]+',1)'; cx2.strokeStyle='rgba('+hue[2]+',.95)'; cx2.lineWidth=3; cx2.beginPath();
    const n=96, base=c*.24;
    for(let i=0;i<=n;i++){ const a=i/n*6.283, wob=Math.sin(a*7+t*.006)*amp*c*.07+Math.sin(a*3-t*.004)*amp*c*.05, r=base+wob;
      const x=c+Math.cos(a)*r, y=c+Math.sin(a)*r; i?cx2.lineTo(x,y):cx2.moveTo(x,y); }
    cx2.closePath(); cx2.stroke();
    cx2.shadowBlur=0; cx2.fillStyle='rgba(255,255,255,'+(.55+amp*.4)+')'; cx2.beginPath(); // the "A" triangle at the heart
    const tr=c*.1*(1+amp*.5); cx2.moveTo(c,c-tr); cx2.lineTo(c+tr*.9,c+tr*.7); cx2.lineTo(c-tr*.9,c+tr*.7); cx2.closePath(); cx2.fill();
  }
  function loop(ts){ t=ts; if(!matchMedia('(prefers-reduced-motion:reduce)').matches) aurora(); drawCore(); requestAnimationFrame(loop); }
  requestAnimationFrame(loop);
})();

/* ===== Companion tab ===== */
(function(){
  const $=id=>document.getElementById(id); if(!$('tab-companion')) return;
  let picked=0;
  for(let i=1;i<=10;i++){ const b=document.createElement('button'); b.className='ghost'; b.textContent=i; b.onclick=()=>{picked=i; [...$('cp-scale').children].forEach(x=>x.classList.toggle('primary',x===b));}; $('cp-scale').append(b); }
  async function post(body){ return fetch('/api/app/companion',{method:'POST',headers:{'X-PacMan':'1','Content-Type':'application/json'},body:JSON.stringify(body)}).then(r=>r.json()); }
  function chart(rows){ const c=$('cp-chart'),x=c.getContext('2d'); x.clearRect(0,0,c.width,c.height); if(rows.length<2){ x.fillStyle='#9d8fcf'; x.font='14px Segoe UI'; x.fillText('Log a few days to see your trend',10,60); return }
    x.strokeStyle='rgba(150,110,255,.25)'; for(let g=1;g<=10;g+=3){const y=c.height-(g/10)*c.height+0; x.beginPath(); x.moveTo(0,y); x.lineTo(c.width,y); x.stroke()}
    const gr=x.createLinearGradient(0,0,c.width,0); gr.addColorStop(0,'#9BE7FF'); gr.addColorStop(.55,'#b9f6ff'); gr.addColorStop(1,'#C45BFF'); x.strokeStyle=gr; x.lineWidth=3; x.beginPath();
    rows.forEach((r,i)=>{const px=i/(rows.length-1)*(c.width-16)+8, py=c.height-8-(r.score-1)/9*(c.height-16); i?x.lineTo(px,py):x.moveTo(px,py)}); x.stroke(); }
  async function load(){ try{ const d=await fetch('/api/app/companion').then(r=>r.json()); $('cp-state').textContent=d.active?'Talk mode is on':'Not in a talk'; $('cp-report').textContent=d.report; chart(d.mood);
      const ex=$('cp-ex'); if(!ex.children.length) d.exercises.forEach(n=>{const b=document.createElement('button'); b.className='ghost'; b.textContent=n; b.onclick=async()=>{await post({action:'exercise',name:n}); document.querySelector('[data-tab=assistant]').click()}; ex.append(b)}); }catch(e){} }
  $('cp-start').onclick=async()=>{ await post({action:'start'}); document.querySelector('[data-tab=assistant]').click(); };
  $('cp-end').onclick=async()=>{ await post({action:'end'}); load(); };
  $('cp-log').onclick=async()=>{ if(!picked){ $('cp-report').textContent='Pick a number from 1 to 10 first.'; return } const r=await post({action:'mood',score:picked,note:$('cp-note').value}); $('cp-note').value=''; await load(); $('cp-report').textContent=r.message+'  '+$('cp-report').textContent; };
  document.querySelector('[data-tab=companion]').addEventListener('click',load);
})();

// ---- Files and Browser pages: real tools through the same registry and Guardian
async function runTool(tool,args,out){ out.textContent='working…'; try{ const r=await post('/api/app/tool',{tool,args}); out.textContent=(r.ok?'':'Failed: ')+(r.output||'(nothing returned)') }catch(e){ out.textContent='Failed: '+e.message } }
$('f-search').onclick=()=>{ const q=$('f-query').value.trim(); if(q) runTool('fs.search',{root:$('f-path').value||'.',query:q},$('f-out')) };
$('f-big').onclick=()=>runTool('disk.usage',{},$('f-out'));
$('f-ask').onclick=()=>{ const p=$('f-path').value.trim(); goChat(p?('summarize the files in '+p):'what are the biggest files on my computer') };
$('b-search').onclick=()=>{ const q=$('b-query').value.trim(); if(q) runTool('browser.search',{query:q},$('b-out')) };
$('b-research').onclick=()=>{ const q=$('b-query').value.trim(); if(q) goChat('research '+q) };
$('w-go').onclick=()=>{ const u=$('w-url').value.trim(); if(u) runTool('browser.go',{url:u},$('b-out')) };
$('w-read').onclick=()=>runTool('browser.page',{},$('b-out'));
$('w-ctl').onclick=()=>runTool('browser.controls',{},$('b-out'));
$('w-back').onclick=()=>runTool('browser.back',{},$('b-out'));
$('w-snap').onclick=()=>runTool('browser.snap',{},$('b-out'));
$('w-close').onclick=()=>runTool('browser.close',{},$('b-out'));
$('w-click').onclick=()=>{ const n=$('w-n').value.trim(); if(n) runTool('browser.click',{n},$('b-out')) };
$('w-type').onclick=()=>{ const n=$('w-n').value.trim(); if(n) runTool('browser.type',{n,text:$('w-text').value},$('b-out')) };
$('w-enter').onclick=()=>runTool('browser.enter',{},$('b-out'));
$('b-read').onclick=()=>{ const u=$('b-url').value.trim(); if(u) runTool('browser.fetch',{url:u},$('b-out')) };
$('b-open').onclick=()=>{ const u=$('b-url').value.trim(); if(u) runTool('browser.open',{url:u},$('b-out')) };

function loadAgents(){ runTool('autopilot.status',{},$('ag-auto')); runTool('bg.list',{},$('ag-bg')); runTool('mission.status',{},$('ag-mission')); runTool('overnight.list',{},$('ag-night')) }
$('ag-refresh').onclick=loadAgents; $('ag-stop').onclick=async()=>{ await runTool('autopilot.cancel',{},$('ag-auto')); setTimeout(loadAgents,800) };
document.querySelector('[data-tab=agents]').addEventListener('click',loadAgents);

// ---- the Pakman screen
function growJv(){ const a=$('jv-ask'); a.style.height='auto'; a.style.height=Math.min(a.scrollHeight,140)+'px' }
$('jv-ask').addEventListener('input',growJv);
let hushSent=0;                                             // starting to type while Pakman talks quiets it (once per reply)
for(const id of ['jv-ask','ask']) $(id).addEventListener('input',()=>{ if(window.PK&&PK.state==='speaking'&&Date.now()-hushSent>4000){ hushSent=Date.now(); post('/api/app/voice',{action:'interrupt'}).catch(()=>{}) } });
$('jv-ask').addEventListener('keydown',e=>{ if(e.key==='Enter' && !e.shiftKey && !e.isComposing){ e.preventDefault(); $('jv-form').requestSubmit() } });
$('jv-form').onsubmit=e=>{ e.preventDefault(); submitFrom($('jv-ask')) };
$('jv-attach').onclick=()=>$('filepick').click();
// Pakman's own window is in front when you press this, so give you 3 seconds to switch to what you want it to see
let jvHold=0;
document.querySelectorAll('#jv-suggest button').forEach(b=>b.addEventListener('click',()=>{ if(b.dataset.say) sendText(b.dataset.say); else { const a=$('jv-ask'); a.value=b.dataset.fill; a.focus(); growJv() } }));
$('jv-mic').onclick=async()=>{ const st=$('jv-state'); jvHold=Date.now()+2500; st.textContent='starting the microphone…';
  try{ const r=await post('/api/app/voice',{action:'listen'}); jvHold=Date.now()+(r.ok?10000:15000); st.textContent=r.ok?'listening… go ahead':r.message; $('jv-mic').classList.toggle('on',!!r.ok) }
  catch(e){ jvHold=Date.now()+8000; st.textContent=e.message } };
$('jv-look').onclick=()=>{ let n=3; jvHold=Date.now()+3600; const st=$('jv-state'); const tick=()=>{ if(n===0){ st.textContent='looking'; sendText('what am I looking at'); return } st.textContent='switch to the window you want me to see… '+n; n--; setTimeout(tick,1000) }; tick() };
$('jv-ask').addEventListener('paste',async e=>{ for(const it of (e.clipboardData&&e.clipboardData.items)||[]) if(it.kind==='file'){ const f=it.getAsFile(); if(f){ e.preventDefault(); await addFile(f) } } });
$('jv-stop').onclick=()=>$('stopgen').onclick();
$('jv-menu').onclick=()=>showTab('home');
$('jv-new').onclick=()=>$('newconv').onclick();
let jvText='', hearAsked=false;
$('jv-brain-go').onclick=async()=>{ try{ await post('/api/app/ollama',{action:'pull',model:(S.ollama||{}).recommended}) }catch(e){ toast(e.message) } poll() };
$('jv-brain-no').onclick=async()=>{ try{ await post('/api/app/ollama',{action:'dismiss_upgrade'}) }catch(e){} poll() };
$('jv-update-go').onclick=async()=>{ $('jv-update-msg').textContent='Downloading and checking the new version…'; try{ const r=await post('/api/app/update',{action:'install'}); $('jv-update-msg').textContent=r.message||r.error||'' }catch(e){ $('jv-update-msg').textContent=e.message } };
$('jv-update-later').onclick=async()=>{ try{ await post('/api/app/update',{action:'later'}) }catch(e){} poll() };
for(const [id,ans] of [['jv-hear-yes','yes'],['jv-hear-no','no'],['jv-hear-x','dismiss']])
  $(id).onclick=async()=>{ try{ await post('/api/app/hearcheck',{answer: ans==='dismiss' && S.hearcheck && S.hearcheck.active ? 'cancel' : ans}) }catch(e){} poll() };
$('jv-copy').onclick=()=>{ if(jvText) copyText(jvText) };
// The Pakman screen shows only what Pakman says, in plain words: no tool names, file paths, raw links, JSON or tracebacks
// (the Assistant page still has the full detail).
const TOOLNAME=/`?\b(?:browser|image|fs|terminal|app|calls|web|spotify|media|memory|system|services|desk|screen|vision|dev|git|bg|learn|research|notes|phone|net|security|guardian|clipboard|window|kb|math|weather|schedule|task|tasks|agent|agents)\.[a-z_]{2,}\b`?/g;
function plain(text){
  const out=[];
  for(let line of String(text||'').split('\n')){
    const t=line.trim();
    if(/^\[\[image:[^\]]+\]\]$/.test(t)){ out.push(t); continue }
    if(/^(Traceback|File ".*", line|\[tool|tool_result|```)/.test(t)) continue;
    if(/^[\[{].*["']\s*:/.test(t)) continue;                                   // a JSON blob
    if(/^\**sources?\**:?\**$/i.test(t)) break;                                    // the source list stays on the Assistant page
    line=line.replace(new RegExp('\\b(?:I\\s+)?(?:used|using|via|ran|called)\\s+(?:the\\s+)?'+TOOLNAME.source+'(?:\\s+tool)?\\s*(?:and\\s+|to\\s+)?','g'),'');
    line=line.replace(/\bSaved (?:as|to) \S+/g,'').replace(/(?:[A-Za-z]:\\|\\\\)[^\s'"<>|]+/g,'').replace(/(?:^|\s)\/(?:home|tmp|usr|var|root|Users)\/\S+/g,' ')
      .replace(/\[([^\]]+)\]\((https?:[^)]+)\)/g,'$1').replace(/https?:\/\/(?:www\.)?([^\/\s)]+)\S*/g,'$1').replace(TOOLNAME,'')
      .replace(/\(\s*\)|\s+([.,;:!?])/g,'$1').replace(/[ \t]{2,}/g,' ');
    if(/^\s*(?:[-*•]|\d+\.)?\s*(?:[a-z0-9-]+\.)+[a-z]{2,}\s*$/i.test(line)) continue;   // a line that was only a link
    line=line.replace(/\s+$/,''); out.push(line.replace(/^(\s*)([a-z])/,(m,a,b)=>a+b.toUpperCase()));
  }
  const r=out.join('\n').replace(/\n{3,}/g,'\n\n').trim();
  return r || (String(text||'').trim()?'Done.':'');
}
window.PKplain=plain;
function jvRender(){
  if(!S) return; const box=$('jv-reply'); let text='', cls='jvreply';
  if(S.busy){ text=S.live||''; cls+=' live' }
  else { const rows=S.transcript.filter(m=>m.who==='pacman'||m.who==='pakman'||m.who==='system'); const last=rows[rows.length-1]; const lastYou=[...S.transcript].reverse().find(m=>m.who==='you');
    if(last && (!lastYou || last.ts>=lastYou.ts-1)){ text=last.text; if(last.who==='system') cls+=' dim' } else if(!last){ text='' } else { text=last.text } }
  { const lu=[...S.transcript].reverse().find(m=>m.who==='you'); const v0=S.voice||{}; const h=v0.heard?('🎤 '+v0.heard):(lu?lu.text:''); const hb=$('jv-heard'); if(hb.textContent!==h) hb.textContent=h }
  { const cb=$('jv-call'); const c=S.call; cb.hidden=!c; if(c){ const sig=JSON.stringify(c); if(cb.dataset.sig!==sig){ cb.dataset.sig=sig; clear(cb);
      cb.append(el('div','jvcallhead','📞 On a call with '+c.who+' · '+Math.floor(c.secs/60)+':'+String(c.secs%60).padStart(2,'0'))); for(const l of c.lines) cb.append(el('div','jvcallline',l)) } } }
  { const h=S.hearcheck, hb=$('jv-hear'); hb.hidden=!h; if(h){ if($('jv-hear-msg').textContent!==h.message) $('jv-hear-msg').textContent=h.message;
      $('jv-hear-yes').hidden=$('jv-hear-no').hidden=!h.active }
    if(!S.hear_confirmed && !hearAsked && !S.hearcheck){ hearAsked=true; setTimeout(()=>{ if(S && !S.hear_confirmed && !S.hearcheck) post('/api/app/hearcheck',{answer:'start'}).then(poll).catch(()=>{}) },2500) } }
  renderAudioCheck();
  renderVoiceLive();
  { const ol=S.ollama||{}, pu=S.pull||{}, box=$('jv-brain'); const pulling=pu.model&&!pu.done;
    const offer=ol.ollama_running&&ol.recommended&&!ol.has_recommended&&S.upgrade_dismissed!==ol.recommended;
    box.hidden=!(offer||pulling)||!!S.hearcheck; if(!box.hidden){
      const m=pulling?('Downloading my smarter brain ('+pu.model+')… '+(pu.pct||0)+'%'):pu.error?('That download stopped: '+pu.error):
        ('I can get a smarter brain for your PC: '+ol.recommended+'. Free, runs on your graphics card, no account. It makes me much better at doing what you ask.');
      if($('jv-brain-msg').textContent!==m) $('jv-brain-msg').textContent=m; $('jv-brain-bar').style.width=(pulling?(pu.pct||0):0)+'%';
      $('jv-brain-go').hidden=$('jv-brain-no').hidden=!!pulling } }
  { const e=(S.voice&&S.voice.ears)||''; if($('v-ears').textContent!==e) $('v-ears').textContent=e }
  { const u=S.update, ub=$('jv-update'); ub.hidden=!u||!!S.hearcheck; if(u){ const m='A new version of Pakman is ready ('+u.version+'). It keeps all your settings and memory.'; if($('jv-update-msg').textContent!==m) $('jv-update-msg').textContent=m } }
  text=plain(text); $('jv-suggest').hidden=!!(text||S.busy||S.call||S.hearcheck); jvText=text; const sig=cls+'|'+text; if(box.dataset.sig!==sig){ box.dataset.sig=sig; box.className=cls; clear(box);
    mdInto(box, text, true); box.scrollTop=S.busy?box.scrollHeight:0 }
  const v=S.voice||{}; if(Date.now()>jvHold) $('jv-mic').classList.remove('on'); if(Date.now()>jvHold) $('jv-state').textContent = S.estop?'stopped': v.speaking?'speaking': S.busy?'thinking': (v.running?(v.listening?'listening':'ready'):'');
  $('jv-stop').hidden=!S.busy; $('jv-send').hidden=!!S.busy && !$('jv-ask').value.trim();
  const a=S.ai||{}; const bad = a.running===false || a.reachable===false || a.responding===false || S.estop; const dot=$('jv-dot'); dot.classList.toggle('bad',!!bad);
  dot.title = S.estop?'Emergency stop is on': a.running===false?'The AI engine (Ollama) is not running':a.reachable===false?'The AI engine is not answering':a.responding===false?('The last request failed: '+(a.last_error||'')):'Everything is fine';
}
// the triangle: breathes when idle, follows your voice when listening, pulses with its own speech
(function(){ const c=$('jv-tri'), x=c.getContext('2d'); let t0=performance.now(), amp=0, spin=0;
  const reduce=window.matchMedia&&window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  // a slowly turning sphere of connected points (a "plexus") that swells and brightens when Pakman talks
  const NP=96, P=[], E=[];
  for(let i=0;i<NP;i++){ const y=1-2*(i+.5)/NP, r=Math.sqrt(1-y*y), a=i*2.39996; P.push([r*Math.cos(a), y, r*Math.sin(a), Math.random()*6.28]) }
  for(let i=0;i<NP;i++) for(let j=i+1;j<NP;j++){ const d=Math.hypot(P[i][0]-P[j][0],P[i][1]-P[j][1],P[i][2]-P[j][2]); if(d<.42) E.push([i,j]) }
  const Q=new Array(NP);
  function plexus(t,cx,cy,R,amp,st,big){
    const ry=t*(st==='busy'?.55:st==='speaking'?.3:.12), rx=.35+Math.sin(t*.2)*.15, cY=Math.cos(ry), sY=Math.sin(ry), cX=Math.cos(rx), sX=Math.sin(rx);
    for(let i=0;i<NP;i++){ const p=P[i]; const k=1+amp*(.10+.16*Math.sin(t*6+p[3]));
      const X=p[0]*cY+p[2]*sY, Z=-p[0]*sY+p[2]*cY, Y=p[1]; const Y2=Y*cX-Z*sX, Z2=Y*sX+Z*cX; const f=1/(1.9-Z2*.6);
      Q[i]=[cx+X*R*k*f*1.35, cy+Y2*R*k*f*1.35, Z2] }
    const base=big?.55:.34, glow=base+amp*(big?.45:.5);
    x.shadowBlur=0; x.lineWidth=big?1.1:.8;
    for(const [i,j] of E){ const a=Q[i], b=Q[j], z=(a[2]+b[2])/2; x.globalAlpha=Math.max(.03,(z+1.2)/2.2*glow*.55); x.strokeStyle=z>0?'#9BE7FF':'#C45BFF';
      x.beginPath(); x.moveTo(a[0],a[1]); x.lineTo(b[0],b[1]); x.stroke() }
    for(let i=0;i<NP;i++){ const q=Q[i]; x.globalAlpha=Math.max(.08,(q[2]+1.2)/2.2*glow); x.fillStyle=q[2]>0?'#DDF7FF':'#DDB0FF';
      x.beginPath(); x.arc(q[0],q[1],(big?2.2:1.6)*(1+(q[2]+1)*.4),0,6.283); x.fill() }
    x.globalAlpha=1 }
  function tri(cx,cy,r,rot){ x.beginPath(); for(let i=0;i<3;i++){ const a=rot+i*2*Math.PI/3-Math.PI/2; const px=cx+r*Math.cos(a), py=cy+r*Math.sin(a); i?x.lineTo(px,py):x.moveTo(px,py) } x.closePath() }
  function frame(now){ requestAnimationFrame(frame); if(!$('tab-pakman').classList.contains('on')) return;
    const t=(now-t0)/1000, st=(window.PK&&PK.state)||'idle', lvl=(window.PK&&PK.level)||0;
    let target = st==='speaking' ? .45+.45*Math.abs(Math.sin(t*9.3))*Math.abs(Math.sin(t*3.1+1)) : st==='listening' ? .15+lvl*.9 : st==='busy' ? .5+.25*Math.sin(t*5) : .08+.05*Math.sin(t*1.4);
    if(reduce) target=.1; amp+=(target-amp)*.18; spin+= (st==='busy'?.018:st==='speaking'?.006:.0015);
    const W=c.width,H=c.height,cx=W/2,cy=H*.56,R=H*.36; x.clearRect(0,0,W,H);
    const style=(S&&S.morning&&S.morning*1000>Date.now())?'sphere':((S&&S.settings&&S.settings['ui.core_style'])||'both');
    if(style!=='triangle') plexus(t, cx, style==='sphere'?H*.5:cy, style==='sphere'?H*.42:R*1.22, amp, st, style==='sphere');
    if(style==='sphere'){ x.globalAlpha=1; return }
    const g=x.createLinearGradient(cx-R,cy-R,cx+R,cy+R); g.addColorStop(0,'#9BE7FF'); g.addColorStop(1,'#C45BFF');
    x.lineJoin='round'; x.shadowColor='#9BE7FF';
    for(let k=5;k>=0;k--){ const s=R*(.42+k*.13)*(1+amp*(.05+k*.035)); x.globalAlpha=Math.max(.08,.95-k*.15); x.lineWidth=k===0?3.5:2; x.shadowBlur=k===0?26:10;
      x.strokeStyle=k%2?'#C45BFF':'#9BE7FF'; if(k===0) x.strokeStyle=g; tri(cx,cy+(k*3),s,(k%2?-1:1)*Math.sin(spin+k)*(st==="busy"?.3:st==="speaking"?.09:.035)); x.stroke() }
    x.globalAlpha=.08+amp*.22; x.shadowBlur=0; x.fillStyle=g; tri(cx,cy,R*.4*(1+amp*.1),0); x.fill();
    x.globalAlpha=1; }
  requestAnimationFrame(frame) })();

(function(){
  const say=t=>{$('ph-msg').textContent=t};
  const run=async b=>{ try{ const d=await post('/api/app/phone',b); show(d); return d }catch(e){ say(e.message); return null } };
  function show(d){ $('ph-state').textContent=!d.configured?'No bot yet':(d.paired?('Paired: '+d.paired+' phone(s)'):'Bot saved, not paired yet'); $('ph-push').checked=!!d.push; if($('ph-voice')) $('ph-voice').checked=!!d.voice_notes; if(d.briefing_time) $('ph-time').value=d.briefing_time; }
  $('ph-save').addEventListener('click',async()=>{ const d=await run({action:'set_token',token:$('ph-token').value}); if(d){ $('ph-token').value=''; say('Token saved.') } });
  $('ph-pair').addEventListener('click',async()=>{ const d=await run({action:'pair'}); if(d&&d.code){ $('ph-code').textContent=d.code; say('Valid for '+d.minutes+' minutes.') } });
  $('ph-test').addEventListener('click',async()=>{ if(await run({action:'test'})) say('Sent. Check your phone.') });
  $('ph-set').addEventListener('click',async()=>{ if(await run({action:'settings',push:$('ph-push').checked,voice_notes:!!($('ph-voice')&&$('ph-voice').checked),briefing_time:$('ph-time').value})) say('Saved.') });
  $('ph-brief').addEventListener('click',async()=>{ if(await run({action:'briefing'})) say('Briefing sent.') });
  document.querySelector('[data-tab=phone]').addEventListener('click',()=>run({action:'status'}));
})();

// ---- Wi-Fi phone companion (Phone page): real state from /api/app/phone remote_* actions; textContent only
(function(){
  const say=(t,bad)=>{ const m=$('rc-msg'); m.textContent=t; m.className='small '+(bad?'bad':'') };
  const ago=t=>t?new Date(t*1000).toLocaleString():'never';
  function show(r){ if(!r) return;
    $('rc-state').textContent=r.running?'On: listening on your Wi-Fi':(r.enabled?'On, but not listening (see message)':'Off');
    $('rc-url').textContent=r.url?('Address: '+r.url):''; $('rc-fp').textContent=r.fingerprint?('Certificate SHA-256: '+r.fingerprint):'';
    if(!r.pairing_open){ $('rc-code').textContent=''; if($('rc-qr')) clear($('rc-qr')) }
    const box=$('rc-devs'); box.replaceChildren();
    if(!r.devices.length){ const d=document.createElement('div'); d.className='dim small'; d.textContent='No phones paired.'; box.appendChild(d) }
    for(const d of r.devices){ const row=document.createElement('div'); row.className='row';
      const t=document.createElement('span'); t.className='small'; t.textContent=d.name+' ('+d.kind+') · paired '+ago(d.paired)+' · last seen '+ago(d.last_seen)+(d.check?' · check code '+d.check:'');
      const b=document.createElement('button'); b.className='mini ghost'; b.textContent='Revoke'; b.setAttribute('aria-label','Revoke '+d.name);
      b.addEventListener('click',()=>run({action:'remote_revoke',device:d.id},'Revoked '+d.name+'.'));
      row.append(t,b); box.appendChild(row) } }
  async function run(body,ok){ try{ const d=await post('/api/app/phone',body); show(d.remote);
      if(d.pairing){ $('rc-code').textContent=d.pairing.code; drawQR($('rc-qr'),d.pairing.qr||[],'QR code: scan it with the phone camera to open the page with the code filled in'); say('Code valid for '+d.pairing.minutes+' minutes.') } else if(ok) say(ok);
      return d }catch(e){ say(e.message,true); run0(); return null } }
  async function run0(){ try{ const d=await post('/api/app/phone',{action:'remote_status'}); show(d.remote) }catch(e){} }
  $('rc-on').addEventListener('click',()=>run({action:'remote_on'},'Companion is on.'));
  $('rc-off').addEventListener('click',()=>run({action:'remote_off'},'Companion is off.'));
  $('rc-pair').addEventListener('click',()=>run({action:'remote_pair'}));
  $('rc-revall').addEventListener('click',()=>run({action:'remote_revoke_all'},'Every phone unpaired.'));
  $('rc-cert').addEventListener('click',()=>run({action:'remote_new_cert'},'New certificate made: every phone will see a new fingerprint.'));
  document.querySelector('[data-tab=phone]').addEventListener('click',run0);
})();

// ---- System page: live numbers from /api/app/system (polled only while the page is open)
let sysTimer=null;
function pct(v){ return (v==null||isNaN(v))?'–':Math.round(v)+'%' }
function bar(id,v){ const b=$(id); if(b){ b.style.width=Math.max(0,Math.min(100,v||0))+'%'; b.className=(v>90?'hot':v>70?'warm':'') } }
function factRows(box, rows){ clear(box); for(const [k,v,ok] of rows){ const r=el('div','fact'); r.append(el('span','dim',k), el('span',ok===false?'bad':ok===true?'ok':null,v)); box.append(r) } }
async function loadSystem(){
  let d; try{ d=await api('/api/app/system') }catch(e){ return }
  $('sy-cpu').textContent=pct(d.cpu); bar('sy-cpu-bar',d.cpu); $('sy-cpu-note').textContent=(d.cores?d.cores+' cores':'')+(d.temp?' · '+Math.round(d.temp)+'°C':'')+(d.uptime?' · up '+d.uptime:'');
  $('sy-mem').textContent=pct(d.mem_pct); bar('sy-mem-bar',d.mem_pct); $('sy-mem-note').textContent=d.mem||'';
  $('sy-disk').textContent=pct(d.disk_pct); bar('sy-disk-bar',d.disk_pct); $('sy-disk-note').textContent=d.disk_free?(d.disk_free+' free'):'';
  const g=$('sy-gpu'); clear(g);
  if(!d.gpus||!d.gpus.length) g.append(el('div','dim small','No NVIDIA graphics card reported (nvidia-smi not found). The AI runs on the processor.'));
  else for(const x of d.gpus){ g.append(el('div',null,x.name)); factRows(g.appendChild(el('div')),[['Busy',pct(x.util)],['Video memory',x.mem_total_mb?(Math.round(x.mem_used_mb)+' / '+Math.round(x.mem_total_mb)+' MB'):'–'],['Temperature',x.temp!=null?Math.round(x.temp)+'°C':'–']]) }
  const a=d.ai||{}; factRows($('sy-ai'),[['Installed',a.installed?'yes':'no',!!a.installed],['Running',a.running?'yes':'no',!!a.running],['Reachable',a.reachable?'yes':'no',!!a.reachable],['Model',a.model||'none chosen',!!a.model_installed],['Loaded in memory',a.loaded?'yes':'no'],['Last answer',a.responding===true?'ok':a.responding===false?'failed':'not yet',a.responding]]);
  factRows($('sy-app'),[['Version','v'+d.app.version],['Abilities',String(d.app.tools)],['Internet',d.online==null?'checking…':d.online?'connected':'offline',d.online],['Voice',d.voice.running?'listening':'off'],['Emergency stop',d.app.estop?'ON':'off',!d.app.estop]]);
  const pr=$('sy-procs'); clear(pr); const t=el('table','proctab'); const hd=el('tr'); for(const h of ['Program','PID','CPU','Memory','']) hd.append(el('th',null,h)); t.append(hd);
  for(const p of d.procs){ const r=el('tr'); r.append(el('td',null,p.name),el('td','dim',String(p.pid)),el('td',null,p.cpu+'%'),el('td',null,p.mem)); const c=el('td'); const b=el('button','mini ghost','End'); b.onclick=()=>runTool('app.kill',{name:p.name},$('sy-procs-out')); c.append(b); r.append(c); t.append(r) }
  pr.append(t);
}
document.querySelectorAll('.tab').forEach(b=>b.addEventListener('click',()=>{ clearInterval(sysTimer); sysTimer=null; if(b.dataset.tab==='health'){ loadSystem(); sysTimer=setInterval(loadSystem,3000) } }));
// ---- network map (blueprint 413/434): internet -> router -> your devices; names are device-supplied text (textContent only)
const SVGNS='http://www.w3.org/2000/svg';
// a QR code from the server's module rows ('0101...'), drawn as SVG rects (no images, no inline styles)
function drawQR(box,rows,label){ if(!box) return; clear(box); if(!rows||!rows.length) return; const n=rows.length, b=4, W=n+2*b;
  const svg=document.createElementNS(SVGNS,'svg'); svg.setAttribute('viewBox','0 0 '+W+' '+W); svg.setAttribute('role','img'); svg.setAttribute('aria-label',label||'QR code'); svg.setAttribute('class','qrsvg'); svg.setAttribute('shape-rendering','crispEdges');
  const bg=document.createElementNS(SVGNS,'rect'); bg.setAttribute('width',W); bg.setAttribute('height',W); bg.setAttribute('fill','#fff'); svg.append(bg);
  let d=''; rows.forEach((r,y)=>{ for(let x=0;x<r.length;x++) if(r[x]==='1') d+='M'+(x+b)+','+(y+b)+'h1v1h-1z' });
  const path=document.createElementNS(SVGNS,'path'); path.setAttribute('d',d); path.setAttribute('fill','#000'); svg.append(path); box.append(svg) }
function svgEl(tag,attrs,cls){ const e=document.createElementNS(SVGNS,tag); for(const k in (attrs||{})) e.setAttribute(k,String(attrs[k])); if(cls) e.setAttribute('class',cls); return e }
function nmLabel(d){ return d.nickname||d.name||(d.self?'This PC':d.router?'Router':d.ip) }
function nmDetail(d){ const box=$('nm-detail'); clear(box); if(!d) return;
  box.append(el('h4',null,nmLabel(d)));
  factRows(box.appendChild(el('div')),[['Address',d.ip],['Hardware (MAC)',d.mac||'–'],['Name it gave',d.name||'none'],['Kind',d.self?'this PC':d.router?'router (your way to the internet)':'device'],
    ['Private Wi-Fi address',d.random?'yes (usually a phone or tablet)':'no'],['First seen',d.first_seen?new Date(d.first_seen*1000).toLocaleString():'–'],['New since last look',d.new?'yes':'no',!d.new]]);
  if(d.self) return;
  const row=el('div','row'); const inp=el('input'); inp.placeholder='Nickname, e.g. Living room TV'; inp.value=d.nickname||''; inp.setAttribute('aria-label','Nickname for '+d.ip);
  const save=el('button','mini','Save name'); save.onclick=async()=>{ save.disabled=true; try{ const r=await post('/api/app/lanmap',{action:'nick',ip:d.ip,nickname:inp.value}); toast(r.message); if(r.ok){ d.nickname=inp.value.trim(); drawNetMap(NM.last) } }catch(e){ toast(e.message) } save.disabled=false };
  row.append(inp,save); box.append(row) }
const NM={last:null,sel:''};
function drawNetMap(d){ const box=$('nm-map'); clear(box); if(!d) return; NM.last=d;
  const devs=d.devices||[]; const router=devs.find(x=>x.router); const others=devs.filter(x=>x!==router);
  const W=640, H=Math.max(300, 230+Math.ceil(others.length/10)*40), cx=W/2, ry=110;
  const svg=svgEl('svg',{viewBox:'0 0 '+W+' '+H,role:'group','aria-label':'Map of your network: '+devs.length+' device'+(devs.length===1?'':'s')});
  const edges=svgEl('g'), nodes=svgEl('g'); svg.append(edges,nodes);
  const node=(x,y,d,cls,icon)=>{ const g=svgEl('g',{transform:'translate('+x+','+y+')',tabindex:0,role:'button','aria-label':(d?nmLabel(d)+', '+d.ip:'The internet')},'nm-node '+cls);
    g.append(svgEl('circle',{r:cls.includes('router')?22:17})); const ic=svgEl('text',{y:5},'nm-icon'); ic.textContent=icon; g.append(ic);
    const t=svgEl('text',{y:(cls.includes('router')?38:32)}); t.textContent=(d?nmLabel(d):'Internet').slice(0,22); g.append(t);
    if(d){ const pick=()=>{ NM.sel=d.ip; nodes.querySelectorAll('.nm-node').forEach(n=>n.classList.remove('sel')); g.classList.add('sel'); nmDetail(d) };
      g.addEventListener('click',pick); g.addEventListener('keydown',e=>{ if(e.key==='Enter'||e.key===' '){ e.preventDefault(); pick() } });
      if(NM.sel===d.ip) g.classList.add('sel') }
    nodes.append(g); return g };
  node(cx,34,null,'cloud','☁');
  const rx=cx; edges.append(svgEl('line',{x1:cx,y1:34,x2:rx,y2:ry},'nm-edge up'));
  if(router) node(rx,ry,router,'router'+(router.new?' new':''),'⌂');
  const n=others.length, perRow=Math.min(10,Math.max(1,n)), gap=W/(perRow+1);
  others.forEach((x,i)=>{ const row=Math.floor(i/perRow), col=i%perRow, inRow=Math.min(perRow,n-row*perRow); const xx=(W-(inRow-1)*gap)/2+col*gap, yy=210+row*70+(col%2?18:0);
    edges.append(svgEl('line',{x1:rx,y1:ry,x2:xx,y2:yy},'nm-edge'));
    node(xx,yy,x,(x.self?'self':'')+(x.new?' new':''),x.self?'▣':x.random?'▯':'●') });
  box.append(svg);
  const sel=devs.find(x=>x.ip===NM.sel); nmDetail(sel||null) }
async function loadNetMap(action){ const st=$('nm-status'); const btns=[$('nm-load'),$('nm-sweep')]; btns.forEach(b=>b.disabled=true);
  st.textContent=action==='sweep'?'Pinging your own network once, then reading the list…':'Reading the device list Windows keeps…';
  try{ const d=await post('/api/app/lanmap',{action}); drawNetMap(d); const nw=(d.networks||[]).join(', ');
    const fresh=(d.devices||[]).filter(x=>x.new).length;
    st.textContent=(d.devices||[]).length+' device'+((d.devices||[]).length===1?'':'s')+(nw?' on '+nw:'')+(fresh?' · '+fresh+' new since last time':'')+(d.swept?' · looked harder':'')+'. Select a device for details.' }
  catch(e){ st.textContent='Couldn\'t read your network: '+e.message }
  btns.forEach(b=>b.disabled=false) }
if($('nm-load')){ $('nm-load').onclick=()=>loadNetMap('map'); $('nm-sweep').onclick=()=>loadNetMap('sweep') }

// ---- Capability Center: read-only inventory; policy edits remain in Security
let capabilityRows = [];
async function loadCapabilities(){
  const summary=$('cap-summary'), state=$('cap-state'), cats=$('cap-categories');
  if(!summary || !state || !cats) return;
  summary.textContent='Loading registered capabilities…'; state.textContent='';
  try{
    const data=await api('/api/app/capabilities');
    capabilityRows=data.tools||[];
    summary.textContent=data.tool_count+' registered tools · '+data.category_count+' categories';
    state.textContent='Platform: '+data.platform+' · Autonomy: '+data.autonomy+' · Emergency stop: '+(data.emergency_stop?'ACTIVE':'off');
    clear(cats);
    for(const row of data.categories||[]) cats.append(el('div','secrow',row.name+' · '+row.count));
    renderCapabilities();
  }catch(e){ summary.textContent='Could not load capability inventory'; state.textContent=e.message; state.className='small bad' }
}
function renderCapabilities(){
  const box=$('cap-tools'); if(!box) return; clear(box);
  const q=($('cap-filter').value||'').trim().toLowerCase(), risk=$('cap-risk').value;
  const rows=capabilityRows.filter(t=>(!risk||t.risk===risk)&&(!q||[t.name,t.category,t.description].join(' ').toLowerCase().includes(q)));
  if(!rows.length){ box.append(el('div','dim small','No capabilities match this filter.')); return }
  for(const t of rows){
    const row=el('div','secrow'), body=el('div','grow');
    body.append(el('b','mono',t.name),el('div','small dim',t.category+' · '+t.risk+' risk · policy: '+t.policy));
    body.append(el('div','small',t.description));
    body.append(el('div','small dim','Required: '+(t.required.length?t.required.join(', '):'none')+' · Optional: '+(t.optional.length?t.optional.join(', '):'none')+' · Output: '+(t.untrusted_output===true?'untrusted/externally sourced':t.untrusted_output==='conditional'?'conditional trust':'not marked untrusted')));
    row.append(body); box.append(row);
  }
  $('cap-summary').textContent=rows.length+' of '+capabilityRows.length+' tools shown';
}
$('cap-refresh').onclick=loadCapabilities;
// 'Can Pakman operate this PC?' - starts the real self-test (winapp/opselftest.py) and shows each check's result as it is
$('opcheck-run').onclick=async()=>{ const b=$('opcheck-run'), o=$('opcheck-out'); b.disabled=true; o.textContent='Checking…';
  try{ const r=await post('/api/app/opcheck_run',{}); if(!r.ok){ o.textContent=r.message; b.disabled=false; return }
    const end=Date.now()+90000;
    while(Date.now()<end){ await new Promise(z=>setTimeout(z,700)); const s=await api('/api/app/opcheck'); if(!s.running){ o.textContent=s.text||'No result.'; break } }
  }catch(e){ o.textContent=e.message } b.disabled=false };
$('cap-filter').oninput=renderCapabilities;
$('cap-risk').onchange=renderCapabilities;
document.querySelector('[data-tab=capabilities]').addEventListener('click',loadCapabilities);

// ---- Skills: registry (review -> install by hash) and MCP servers. Every button calls the real back end.
let skReviewed=null;
function skOut(id,text,ok){ const o=$(id); o.hidden=false; o.textContent=text; o.className='toolout'+(ok===false?' bad':'') }
async function skAct(body,outId){ try{ const r=await post('/api/app/skills',body); if(outId) skOut(outId,r.message||r.review||'done',r.ok); else toast(r.message||'done'); await loadSkills(); return r }catch(e){ if(outId) skOut(outId,e.message,false); else toast(e.message); return null } }
function skBtn(label,fn,cls){ const b=el('button',cls||'mini',label); b.onclick=fn; return b }
async function loadSkills(){
  let d; try{ d=await api('/api/app/skills') }catch(e){ $('sk-note').textContent=e.message; return }
  $('sk-note').textContent=d.note;
  const sm=$('sk-samples'); clear(sm);
  if(d.samples.length){ sm.append(el('span','dim','Samples: ')); for(const x of d.samples){ sm.append(skBtn(x.name+' ('+x.kind+')',()=>{ $('sk-src').value=x.path; skReview() })) } }
  const box=$('sk-list'); clear(box);
  if(!d.skills.length) box.append(el('div','dim small','No skills installed yet.'));
  for(const s of d.skills){
    const row=el('div','secrow'), body=el('div','grow');
    body.append(el('b','mono',s.name+' '+s.version), el('div','small dim',s.kind+' · '+(s.enabled?'on':'off')+' · '+s.trusted+' · used '+s.uses+'x'));
    body.append(el('div','small',s.description));
    body.append(el('div','small dim','Permissions: '+(s.permissions.length?s.permissions.join(', '):'none')+' · sha256 '+s.hash.slice(0,12)+'…'+(s.commit?' · commit '+s.commit.slice(0,12):'')));
    const btns=el('div','row wrap');
    btns.append(skBtn(s.enabled?'Disable':'Enable',()=>skAct({action:s.enabled?'disable':'enable',name:s.name})));
    btns.append(skBtn('Details',()=>skAct({action:'show',name:s.name},'sk-out')));
    btns.append(skBtn('Run tests',()=>skAct({action:'test',name:s.name},'sk-out')));
    if(s.can_rollback) btns.append(skBtn('Roll back',()=>skAct({action:'rollback',name:s.name})));
    btns.append(skBtn('Uninstall',()=>{ if(confirm('Uninstall the skill '+s.name+' and delete its files?')) skAct({action:'uninstall',name:s.name}) }));
    body.append(btns); row.append(body); box.append(row);
  }
  const ml=$('mcp-list'); clear(ml);
  if(!d.mcp.length) ml.append(el('div','dim small','No MCP servers added.'));
  for(const m of d.mcp){
    const row=el('div','secrow'), body=el('div','grow');
    body.append(el('b','mono',m.name), el('div','small '+(m.approved?'dim':'bad'),m.state));
    body.append(el('div','small mono',m.command+' '+JSON.stringify(m.args)));
    if(Object.keys(m.env).length) body.append(el('div','small dim','env: '+JSON.stringify(m.env)));
    const btns=el('div','row wrap');
    if(!m.approved) btns.append(skBtn('Approve starting this program',()=>{ if(confirm('Allow Pakman to start:\n'+m.command+' '+m.args.join(' '))) skAct({action:'mcp_approve',name:m.name},'mcp-out') }));
    else btns.append(skBtn('Revoke',()=>skAct({action:'mcp_revoke',name:m.name},'mcp-out')));
    btns.append(skBtn(m.enabled?'Disable':'Enable',()=>skAct({action:m.enabled?'mcp_disable':'mcp_enable',name:m.name},'mcp-out')));
    if(m.approved&&m.enabled) btns.append(skBtn('List tools',()=>skAct({action:'mcp_tools',name:m.name},'mcp-out')));
    btns.append(skBtn('Remove',()=>{ if(confirm('Remove the MCP server '+m.name+'?')) skAct({action:'mcp_remove',name:m.name},'mcp-out') }));
    body.append(btns);
    for(const t of m.tools){
      const tr=el('div','row small'); tr.append(el('span','mono',t.name+(t.state==='changed'?' (CHANGED - asks again)':'')));
      const sel=el('select'); sel.setAttribute('aria-label','Policy for '+t.name); for(const p of ['ask','allow','deny']){ const o=el('option',null,p); o.value=p; if(p===t.policy) o.selected=true; sel.append(o) }
      sel.onchange=()=>skAct({action:'mcp_policy',name:m.name,tool:t.name,policy:sel.value},'mcp-out');
      tr.append(sel, el('span','dim',t.description)); body.append(tr);
    }
    row.append(body); ml.append(row);
  }
}
async function skReview(){
  $('sk-install').hidden=true; skReviewed=null;
  const src=$('sk-src').value.trim(); if(!src){ toast('Say where the skill is first'); return }
  skOut('sk-review-out','Reviewing…');
  try{ const r=await post('/api/app/skills',{action:'inspect',source:src}); skOut('sk-review-out',r.review,r.ok); if(r.ok&&r.hash){ skReviewed={source:r.source||src,hash:r.hash}; $('sk-install').hidden=false } }
  catch(e){ skOut('sk-review-out',e.message,false) }
}
$('sk-review').onclick=skReview;
$('sk-install').onclick=async()=>{ if(!skReviewed) return; const r=await skAct({action:'install',source:skReviewed.source,hash:skReviewed.hash},'sk-review-out'); if(r) $('sk-install').hidden=true };
$('mcp-add').onclick=()=>skAct({action:'mcp_add',name:$('mcp-name').value.trim(),command:$('mcp-cmd').value.trim(),args:$('mcp-args').value.trim()||'[]',env:$('mcp-env').value.trim()||'{}'},'mcp-out');
document.querySelector('[data-tab=skills]').addEventListener('click',loadSkills);

// ---- Security center
const QUICK_LABEL={files:'Files (read, write, move)',browser:'Pakman\'s browser and web',commands:'Running commands',apps:'Opening and closing programs'};
async function loadTrust(){ let d; try{ d=await api('/api/app/trust') }catch(e){ return } const box=$('trust-list'); clear(box);
  const line=(t)=>box.append(el('div','check-row',t));
  if(!d.total) line('Nothing: every risky action asks you first ('+(d.autonomy||'default')+' mode).');
  for(const t of d.session_tools) line("Don't ask again this session: "+t);
  for(const t of d.always_allow) line('Always allowed (setting): '+t);
  for(const g of d.step_grants) line('One-time approval waiting to be used: '+g.tool+' ('+g.scope+', '+Math.ceil(g.seconds_left/60)+' min left)');
  for(const s of d.task_trust) line('Trusted desktop task, '+Math.ceil(s/60)+' min left');
  for(const r of d.restrictions) box.append(el('div','dim small','Your rule (kept): '+r));
  for(const e of d.elsewhere) box.append(el('div','dim small','Also: '+e));
  $('trust-revoke').disabled=false; $('trust-revoke').textContent='Revoke all trust and stop all work' }
$('trust-revoke').onclick=async()=>{ const b=$('trust-revoke');
  if(b.dataset.armed!=='1'){ b.dataset.armed='1'; b.textContent='Click again to revoke everything and stop all work'; setTimeout(()=>{ b.dataset.armed=''; b.textContent='Revoke all trust and stop all work' },4000); return }
  b.dataset.armed=''; try{ const r=await post('/api/app/trust',{action:'revoke_all',stop_work:true}); const v=r.revoked||{};
    const grants=(v.session_tools||0)+(v.always_allow||0)+(v.step_grants||0)+(v.task_trust||0), work=(v.missions||0)+(v.agent_jobs||0)+(v.team_missions||0);
    $('trust-msg').textContent='Revoked '+grants+' permission'+(grants===1?'':'s')+' and stopped '+work+' piece'+(work===1?'':'s')+' of agent work. Pakman will ask again before risky actions.' }catch(e){ toast(e.message) } loadTrust() };
async function loadSecurity(){ loadTrust();
  let d; try{ d=await api('/api/app/security') }catch(e){ return }
  const lv=$('sec-level'); lv.className='seclevel '+String(d.level||'').toLowerCase(); lv.textContent=({GREEN:'All clear',YELLOW:'Something to look at',RED:'Needs attention',ESTOP:'Emergency stop is on'})[d.level]||d.level;
  const fill=(id,rows,empty)=>{ const b=$(id); clear(b); if(!rows.length){ b.append(el('div','dim small',empty)); return }
    for(const r of rows){ const x=el('div','secrow'); x.append(el('div',null,r.text));
      if(r.id){ const k=el('button','mini ghost','Dismiss'); k.onclick=async()=>{ await post('/api/app/secact',{action:'ack',id:r.id}); loadSecurity() }; x.append(k) }
      if(r.fix){ const f=el('button','mini','Fix'); f.onclick=async()=>{ try{ const res=await post('/api/app/fix',{fix:r.fix}); toast(res.message||'Done') }catch(e){ toast(e.message) } loadSecurity() }; x.append(f) }
      if(r.action==='resume'){ const f=el('button','mini primary','Resume'); f.onclick=()=>$('resume').click(); x.append(f) }
      b.append(x) } };
  fill('sec-critical',d.groups.critical,'Nothing. No threats, the audit log is intact.');
  fill('sec-setup',d.groups.setup,'Nothing to fix.');
  fill('sec-optional',d.groups.optional,'Everything optional is set up.');
  fill('sec-info',d.groups.info,'No notices.');
  const q=$('sec-quick'); if(!q.contains(document.activeElement)){ clear(q);
    for(const k of Object.keys(QUICK_LABEL)){ const lab=el('label',null,QUICK_LABEL[k]); const s=el('select'); for(const [v,t] of [['','Default'],['ask','Always ask'],['allow','Allow (still asks for dangerous)'],['deny','Never']]){ const o=el('option',null,t); o.value=v; s.append(o) }
      s.value=d.quick[k]||''; s.onchange=async()=>{ try{ await post('/api/app/secact',{action:'quick',area:k,policy:s.value}); toast('Saved') }catch(e){ toast(e.message) } }; lab.append(s); q.append(lab) } }
  $('sec-safe').checked=!!d.safe_mode;
  $('sec-vault').textContent='Secrets: '+(d.vault==='n/a'?'no Vault yet (Settings > Vault)':'Vault is '+d.vault)+' · audit log '+(d.audit_ok?'intact':'FAILED its check');
  const hb=$('sec-history'); clear(hb); if(!d.history.length) hb.append(el('div','dim small','No actions yet.'));
  for(const r of d.history){ const x=el('div','histrow '+r.kind); x.append(el('span','ts',fmtTime(r.ts)), el('span','hk',r.kind==='call'?'ran':r.kind==='result'?(r.ok?'ok':'failed'):r.kind), el('span','mono',r.tool), el('span','dim',r.detail)); hb.append(x) }
}
$('sec-safe').onchange=async e=>{ try{ await post('/api/app/secact',{action:'safe_mode',on:e.target.checked}); toast(e.target.checked?'Safe mode on':'Safe mode off') }catch(x){ toast(x.message) } loadSecurity() };
$('sec-ackall').onclick=async()=>{ await post('/api/app/secact',{action:'ack',id:'all'}); loadSecurity() };
document.querySelector('[data-tab=security]').addEventListener('click',loadSecurity);

// ---- jobs and schedules (Agents page)
async function loadSchedule(){
  let d; try{ d=await api('/api/app/schedule') }catch(e){ return }
  const box=$('sc-list'); clear(box);
  for(const r of d.running){ const x=el('div','secrow'); x.append(el('div',null,'Working now: '+r.prompt)); const c=el('button','mini ghost','Cancel'); c.onclick=async()=>{ await runTool('bg.cancel',{id:String(r.id)},$('sc-msg')); loadSchedule() }; x.append(c); box.append(x) }
  for(const r of d.queued||[]){ const x=el('div','secrow'); x.append(el('div',null,'Waiting to start: '+r.prompt)); const c=el('button','mini ghost','Cancel');
    c.onclick=async()=>{ try{ await post('/api/app/schedact',{action:'bg_cancel',id:r.id}) }catch(e){ toast(e.message) } loadSchedule() }; x.append(c); box.append(x) }
  for(const r of d.review||[]){ const x=el('div','secrow warnrow'); const t=el('div');
    t.append(el('div',null,'Stopped part-way: '+r.prompt), el('div','dim small','Pakman closed while this was running, so it may be half done. Check before running it again.'));
    const again=el('button','mini','Run again'), drop=el('button','mini ghost','Dismiss');
    again.onclick=async()=>{ try{ await post('/api/app/schedact',{action:'bg_rerun',id:r.id}); toast('Started again.') }catch(e){ toast(e.message) } loadSchedule() };
    drop.onclick=async()=>{ try{ await post('/api/app/schedact',{action:'bg_dismiss',id:r.id}) }catch(e){ toast(e.message) } loadSchedule() };
    x.append(t,again,drop); box.append(x) }
  if(!d.jobs.length && !d.running.length && !(d.queued||[]).length && !(d.review||[]).length) box.append(el('div','dim small','Nothing scheduled.'));
  for(const r of d.jobs){ const x=el('div','secrow'); const t=el('div'); t.append(el('div',null,r.what), el('div','dim small',(r.repeats?'Repeats · ':'Once · ')+'next '+new Date(r.next*1000).toLocaleString([], {weekday:'short',hour:'2-digit',minute:'2-digit'})+(r.kind==='reminder'?' · reminder':'')));
    const rm=el('button','mini ghost','Remove'); rm.onclick=async()=>{ try{ await post('/api/app/schedact',{action:'remove',id:r.id}) }catch(e){ toast(e.message) } loadSchedule() }; x.append(t,rm); box.append(x) }
}
$('sc-add').onclick=async()=>{ const what=$('sc-what').value.trim(), when=$('sc-when').value.trim(); if(!what) return;
  if(!when){ $('sc-msg').textContent='Say when (or press Do it now).'; return }
  try{ const r=await post('/api/app/schedact',{action:'add',what,when}); $('sc-msg').textContent=r.message; $('sc-what').value=''; $('sc-when').value='' }catch(e){ $('sc-msg').textContent=e.message } loadSchedule() };
$('sc-now').onclick=async()=>{ const what=$('sc-what').value.trim(); if(!what) return;
  try{ await post('/api/app/schedact',{action:'run_now',what}); $('sc-msg').textContent='Started. The result will appear in the chat.'; $('sc-what').value='' }catch(e){ $('sc-msg').textContent=e.message } loadSchedule() };
document.querySelector('[data-tab=agents]').addEventListener('click',loadSchedule);

// ---- AI calls (Phone page)
async function loadCalls(){ let d; try{ d=await post('/api/app/phone',{action:'ai_recent'}) }catch(e){ return }
  const box=$('ac-list'); clear(box); $('ac-key').placeholder=d.configured?'Key saved (paste a new one to replace it)':'Bland API key';
  for(const c of d.calls){ const x=el('div','secrow'); const t=el('div'); t.append(el('div',null,c.number+' · '+c.status), el('div','dim small',c.goal), el('div',null,c.summary||''));
    if(c.transcript){ const det=el('details'); det.append(el('summary',null,'Transcript'), el('pre','toolout',c.transcript)); t.append(det) } x.append(t); box.append(x) } }
$('ac-save').onclick=async()=>{ try{ const r=await post('/api/app/phone',{action:'ai_key',key:$('ac-key').value}); $('ac-key').value=''; $('ac-out').textContent=r.message }catch(e){ $('ac-out').textContent=e.message } loadCalls() };
$('ac-call').onclick=async()=>{ const number=$('ac-num').value.trim(), goal=$('ac-goal').value.trim(); if(!number||!goal) return; await runTool('calls.ai_call',{number,goal},$('ac-out')); loadCalls() };
document.querySelector('[data-tab=phone]').addEventListener('click',loadCalls);

// ---- memory map: a live, glowing force-directed picture of what Pakman knows and how it connects (drag to move, click to read)
(function(){
  const COL={preference:'#C45BFF',fact:'#9BE7FF',instruction:'#ffd166',project:'#3ddc84',lesson:'#b48cff',goal:'#3ddc84',chat:'#ff9f43'};
  const NAME={preference:'Preference',fact:'Fact',instruction:'Instruction',project:'Project',lesson:'Lesson',goal:'Project',chat:'Conversation'};
  let G=null, run=false, drag=null, pick=null;
  const wrap=$('mem-map'), cv=$('mem-canvas'), x=cv.getContext('2d');
  function size(){ if(document.fullscreenElement===wrap){ cv.width=window.innerWidth; cv.height=window.innerHeight-40 } else { cv.width=1100; cv.height=520 } }
  async function load(){ try{ const d=await api('/api/app/memgraph'); size(); const W=cv.width,H=cv.height; const idx={};
    const kinds=[...new Set(d.nodes.map(n=>n.kind))]; const anchor={}; kinds.forEach((k,i)=>{ const a=i/kinds.length*6.283; anchor[k]=[W/2+Math.cos(a)*W*.25, H/2+Math.sin(a)*H*.25] });
    G={n:d.nodes.map((n,i)=>{ idx[n.id]=i; const an=anchor[n.kind]; return {...n, deg:0, ax:an[0], ay:an[1], x:an[0]+Math.cos(i*2.4)*40, y:an[1]+Math.sin(i*2.4)*40, vx:0, vy:0} }), e:[]};
    for(const [a,b] of d.edges){ const i=idx[a], j=idx[b]; if(i==null||j==null) continue; G.e.push([i,j]); G.n[i].deg++; G.n[j].deg++ }
    const lg=$('mem-legend'); clear(lg); const seenL=new Set(); for(const k of kinds){ if(seenL.has(NAME[k]||k)) continue; seenL.add(NAME[k]||k); const s=el('span','lg'); const dot=el('i'); dot.className='lgdot'; dot.dataset.k=k; s.append(dot, document.createTextNode(' '+(NAME[k]||k))); lg.append(s) }
    if(!run){ run=true; requestAnimationFrame(step) } }catch(e){ toast(e.message) } }
  function step(t){ if(!G||wrap.hidden||!$('tab-memory').classList.contains('on')){ run=false; return } requestAnimationFrame(step);
    const N=G.n, W=cv.width, H=cv.height;
    for(let i=0;i<N.length;i++){ const a=N[i]; for(let j=i+1;j<N.length;j++){ const b=N[j]; let dx=a.x-b.x, dy=a.y-b.y, d2=dx*dx+dy*dy+.01; if(d2>60000) continue; const f=1100/d2; dx*=f; dy*=f; a.vx+=dx; a.vy+=dy; b.vx-=dx; b.vy-=dy } }
    for(const [i,j] of G.e){ const a=N[i], b=N[j]; const dx=b.x-a.x, dy=b.y-a.y, d=Math.hypot(dx,dy)||1, f=(d-80)*.015/d; a.vx+=dx*f; a.vy+=dy*f; b.vx-=dx*f; b.vy-=dy*f }
    for(const n of N){ if(n===drag) continue; n.vx+=(n.ax-n.x)*.0015; n.vy+=(n.ay-n.y)*.0015; n.vx*=.84; n.vy*=.84; n.x=Math.max(14,Math.min(W-14,n.x+n.vx)); n.y=Math.max(24,Math.min(H-14,n.y+n.vy)) }
    x.clearRect(0,0,W,H); x.lineWidth=1;
    for(const [i,j] of G.e){ const a=N[i], b=N[j]; x.globalAlpha=(pick===a||pick===b)?.85:.16; x.strokeStyle=pick===a||pick===b?'#ffffff':'#9BE7FF'; x.beginPath(); x.moveTo(a.x,a.y); x.lineTo(b.x,b.y); x.stroke() }
    const pulse=1+.06*Math.sin((t||0)/500);
    for(const n of N){ const r=(4+Math.sqrt(n.deg)*3+n.w)*(n===pick?1.25:1); x.globalAlpha=pick&&pick!==n?.75:1; x.fillStyle=COL[n.kind]||'#aab'; x.shadowColor=x.fillStyle; x.shadowBlur=n===pick?26:14;
      x.beginPath(); x.arc(n.x,n.y,r*(n.deg>=3?pulse:1),0,6.283); x.fill() }
    x.shadowBlur=0; x.globalAlpha=1; x.fillStyle='#d8eef6'; x.font='12px Inter, Segoe UI, sans-serif';
    for(const n of N) if(n.deg>=3||n.kind==='goal'||n.kind==='chat'||n===pick||N.length<25) { const lab=n.label.slice(0,30)+(n.label.length>30?'…':''); const w=x.measureText(lab).width; x.fillText(lab, n.x+10+w>W-6?n.x-10-w:n.x+10, n.y-8) } }
  function at(ev){ const r=cv.getBoundingClientRect(), mx=(ev.clientX-r.left)*cv.width/r.width, my=(ev.clientY-r.top)*cv.height/r.height;
    let best=null, bd=500; for(const n of (G?G.n:[])){ const d=(n.x-mx)**2+(n.y-my)**2; if(d<bd){ bd=d; best=n } } return [best,mx,my] }
  cv.addEventListener('pointerdown',ev=>{ const [n]=at(ev); if(n){ drag=n; pick=n; $('mem-pick').textContent=(NAME[n.kind]||n.kind)+': '+n.label+'  ('+n.deg+' connection'+(n.deg===1?'':'s')+')'; cv.setPointerCapture(ev.pointerId) } });
  cv.addEventListener('pointermove',ev=>{ if(!drag) return; const [,mx,my]=at(ev); drag.x=mx; drag.y=my; drag.vx=drag.vy=0 });
  cv.addEventListener('pointerup',()=>{ drag=null });
  $('mem-mapbtn').onclick=()=>{ wrap.hidden=!wrap.hidden; $('mem-mapbtn').textContent=wrap.hidden?'Show the memory map':'Hide the memory map'; if(!wrap.hidden) load() };
  $('mem-full').onclick=()=>{ if(document.fullscreenElement) document.exitFullscreen(); else if(wrap.requestFullscreen) wrap.requestFullscreen().catch(()=>{}) };
  document.addEventListener('fullscreenchange',()=>{ if(G) load() });
})();

// ---- Projects workspace
let pjOpen={};
function renderCodeChanges(list){ const box=$('codechanges'); if(!box) return; clear(box);
  if(!list.length){ box.append(el('div','dim','No code jobs yet.')); return }
  for(const c of list){ const row=el('div','card pjcard'+(c.status.indexOf('undone')>=0?' muted':''));
    const when=new Date(c.ts*1000).toLocaleString(); const nw=c.files.filter(f=>f.new).length, ed=c.files.filter(f=>f.edited).length;
    row.append(el('div','pjhead',null,el('h3',null,'#'+c.id+'  '+c.title),el('span','dim small',when+' · '+c.status)));
    row.append(el('div','dim small',c.count+' file(s), '+nw+' new'+(ed?(' · '+ed+' edited by you since (Undo leaves those alone)'):'')+' · '+c.root));
    const fl=el('div','small'); for(const f of c.files) fl.append(el('div',f.edited?'warn':'dim',(f.new?'+ ':'~ ')+f.path+(f.edited?'  (edited since)':''))); row.append(fl);
    if(c.status.indexOf('undone')<0){ const b=el('button','mini ghost','Undo this job');
      b.onclick=async()=>{ b.disabled=true; try{ const r=await post('/api/app/tool',{tool:'code.undo',args:{id:String(c.id)}}); toast(r.output) }catch(e){ toast(e.message) } loadProjects() };
      row.append(el('div','row',null,b)) }
    box.append(row) } }
function renderBacklog(list){ const box=$('backlog'); if(!box) return; clear(box);
  if(!list.length){ box.append(el('div','dim','Nothing in the backlog. Add an item from a project card below, or say "add ... to the backlog for my ... project".')); return }
  for(const it of list){ const row=el('div','card pjcard'+(it.status==='proposed'?' muted':'')); row.dataset.item=String(it.id);
    row.append(el('div','pjhead',null,el('h3',null,'#'+it.id+'  '+it.title),el('span','dim small','P'+it.priority+' · '+it.status+' · '+it.project)));
    if(it.criteria) row.append(el('div','small','Done when: '+it.criteria));
    if(it.waits.length) row.append(el('div','warn small','Waits for #'+it.waits.join(', #')));
    if(it.result) row.append(el('div','dim small',it.result));
    const r=el('div','row');
    if(it.status==='proposed' || it.status==='failed'){ const ab=el('button','mini','Approve'); ab.onclick=async()=>{ ab.disabled=true; try{ const x=await post('/api/app/tool',{tool:'backlog.approve',args:{id:String(it.id)}}); toast(x.output) }catch(e){ toast(e.message) } loadProjects() }; r.append(ab) }
    const db=el('button','mini ghost','Drop'); db.onclick=async()=>{ db.disabled=true; try{ const x=await post('/api/app/tool',{tool:'backlog.drop',args:{id:String(it.id)}}); toast(x.output) }catch(e){ toast(e.message) } loadProjects() }; r.append(db);
    row.append(r); box.append(row) } }
// ---- terminal panel (blueprint 596): preview the risk, then run through the same Guardian as the assistant
async function termPreview(){ const c=$('term-cmd').value.trim(); if(!c) return null; try{ const r=await post('/api/app/termpreview',{command:c});
    $('term-risk').textContent='Risk '+r.level+': '+r.meaning+(r.reason?(' ('+r.reason+')'):''); $('term-risk').className='small'+(r.level>=3?' warn':''); return r }catch(e){ $('term-risk').textContent=e.message; return null } }
if($('term-run')){ $('term-preview').onclick=termPreview;
  // Running goes through the assistant (pages may not call terminal.run directly): same Guardian, and the output lands in the chat
  $('term-run').onclick=async()=>{ const r=await termPreview(); if(!r) return; if(r.level>=4){ $('term-out').textContent='Not run: Guardian blocks this command.'; return }
    const cwd=$('term-cwd').value.trim(); $('term-out').textContent='Sent to the assistant - the output appears in the chat.';
    goChat('run in powershell'+(cwd?(' in '+cwd):'')+': '+$('term-cmd').value.trim()) };
  $('term-cmd').addEventListener('keydown',e=>{ if(e.key==='Enter') $('term-run').click() }) }
if($('bl-work')) $('bl-work').onclick=async()=>{ const b=$('bl-work'); b.disabled=true; await runTool('backlog.work',{},$('bl-out')); b.disabled=false; loadProjects() };
function renderRunning(list){ const box=$('bl-running'); if(!box) return; clear(box);
  for(const r of list) box.append(el('div','warn small','Running: '+r.doing+' - '+r.path)); if($('bl-stop')) $('bl-stop').disabled=!list.length }
if($('bl-stop')) $('bl-stop').onclick=async()=>{ try{ const r=await post('/api/app/tool',{tool:'code.stop',args:{}}); toast(r.output) }catch(e){ toast(e.message) } loadProjects() };
async function loadProjects(){ let d; try{ d=await api('/api/app/projects') }catch(e){ return } renderCodeChanges(d.code_changes||[]); renderBacklog(d.backlog||[]); renderRunning(d.running||[]); const box=$('projectlist'); clear(box);
  if(!d.projects.length) box.append(el('div','dim','No projects yet. Create one above.'));
  for(const p of d.projects){ const c=el('div','card pjcard'+(p.status!=='active'?' muted':'')); const done=p.tasks.filter(t=>t.done).length, tot=p.tasks.length;
    const head=el('div','pjhead'); head.append(el('h3',null,p.title), el('span','dim small',p.status+(tot?(' · '+done+'/'+tot+' tasks'):'')));
    const bar=el('div','meter'); const fill=el('div'); fill.style.width=(tot?Math.round(100*done/tot):0)+'%'; bar.append(fill);
    c.append(head,bar);
    if(p.blockers.length){ const bl=el('div','pjblock'); for(const x of p.blockers) bl.append(el('div',null,x)); c.append(bl) }
    const tl=el('div','pjtasks'); for(const t of p.tasks){ const r=el('label','check'); const cb=el('input'); cb.type='checkbox'; cb.checked=t.done; cb.onchange=async()=>{ await post('/api/app/projact',{action:'toggle',id:p.id,task:t.id}).catch(e=>toast(e.message)); loadProjects() }; r.append(cb,el('span',t.done?'dim':null,t.title)); tl.append(r) } c.append(tl);
    const add=el('div','row'); const ti=el('input'); ti.placeholder='Add a task'; const tb=el('button','mini','Add'); const addTask=async()=>{ if(!ti.value.trim()) return; await post('/api/app/projact',{action:'task',id:p.id,title:ti.value}).catch(e=>toast(e.message)); loadProjects() }; tb.onclick=addTask; ti.addEventListener('keydown',e=>{ if(e.key==='Enter') addTask() }); add.append(ti,tb); c.append(add);
    const nr=el('div','row'); const ni=el('input'); ni.placeholder='Note or blocker'; const nb=el('button','mini','Note'); const bb=el('button','mini ghost','Blocker');
    nb.onclick=async()=>{ if(ni.value.trim()){ await post('/api/app/projact',{action:'note',id:p.id,text:ni.value}).catch(e=>toast(e.message)); loadProjects() } };
    bb.onclick=async()=>{ if(ni.value.trim()){ await post('/api/app/projact',{action:'note',id:p.id,text:ni.value,blocker:true}).catch(e=>toast(e.message)); loadProjects() } }; nr.append(ni,nb,bb); c.append(nr);
    if(p.notes.length){ const det=el('details'); det.append(el('summary',null,'Notes ('+p.notes.length+')')); for(const n of p.notes) det.append(el('div','small',n)); c.append(det) }
    const fr=el('div','row'); if(p.folder){ fr.append(el('span','mono small',p.folder)); const out=el('pre','toolout');
      const sc=el('button','mini','Scan'); sc.onclick=()=>runTool('dev.scan_project',{path:p.folder},out); const tt=el('button','mini','Run tests'); tt.onclick=()=>runTool('dev.test',{path:p.folder},out);
      const rv=el('button','mini','Review changes'); rv.onclick=()=>runTool('project.changes',{name:p.folder},out);
      const ask=el('button','mini ghost','Ask Pakman about it'); ask.onclick=()=>goChat('In my project at '+p.folder+' ('+p.title+'): ');
      fr.append(sc,tt,rv,ask); c.append(fr);
      const br=el('div','row'); const bi=el('input'); bi.placeholder='Backlog item for this project'; bi.setAttribute('aria-label','Backlog item for '+p.title);
      const bc=el('input'); bc.placeholder='Done when… (optional)'; bc.setAttribute('aria-label','Acceptance criteria');
      const bb2=el('button','mini','Add to backlog'); bb2.onclick=async()=>{ if(!bi.value.trim()) return; try{ const x=await post('/api/app/tool',{tool:'backlog.add',args:{title:bi.value,project:p.folder,criteria:bc.value}}); toast(x.output) }catch(e){ toast(e.message) } loadProjects() };
      br.append(bi,bc,bb2); c.append(br);
      if(p.recent.length){ const rd=el('details'); rd.append(el('summary',null,'Recently changed files')); for(const r of p.recent) rd.append(el('div','small mono',new Date(r.ts*1000).toLocaleString([], {month:'short',day:'numeric',hour:'2-digit',minute:'2-digit'})+'  '+r.path)); c.append(rd) }
      c.append(out) }
    else { const fi=el('input'); fi.placeholder='Link a folder, e.g. C:\\Users\\you\\code\\site'; const fb=el('button','mini','Link'); fb.onclick=async()=>{ try{ await post('/api/app/projact',{action:'folder',id:p.id,folder:fi.value}) }catch(e){ toast(e.message) } loadProjects() }; fr.append(fi,fb); c.append(fr) }
    const st=el('div','row'); for(const [a,l] of (p.status==='active'?[['done','Mark done'],['pause','Pause']]:[['resume','Re-open']]).concat([['drop','Remove']])){ const b=el('button','mini ghost',l); b.onclick=async()=>{ await post('/api/app/projact',{action:a,id:p.id}).catch(e=>toast(e.message)); loadProjects() }; st.append(b) } c.append(st);
    box.append(c) } }
$('pj-add').onclick=async()=>{ const title=$('pj-title').value.trim(); if(!title) return; try{ await post('/api/app/projact',{action:'add',title,folder:$('pj-folder').value.trim(),description:$('pj-desc').value.trim()}); $('pj-title').value=''; $('pj-folder').value=''; $('pj-desc').value=''; $('pj-msg').textContent='' }catch(e){ $('pj-msg').textContent=e.message } loadProjects() };
document.querySelector('[data-tab=projects]').addEventListener('click',loadProjects);

// ---- Files: a real folder browser (changes go through the same tools + approvals as the assistant)
let fbPath='', fbArm='', fbSeq=0;
function fmtSize(n){ return n>=1e9?(n/1e9).toFixed(1)+' GB':n>=1e6?(n/1e6).toFixed(1)+' MB':n>=1e3?Math.round(n/1e3)+' KB':n+' B' }
async function fbLoad(path){ const seq=++fbSeq, typed=$('f-path').value; let d; try{ d=await api('/api/app/files?path='+encodeURIComponent(path||'')) }catch(e){ if(seq===fbSeq) $('f-out').textContent=e.message; return }
  if(seq!==fbSeq) return;                                    // a newer folder was asked for while this one loaded: keep the newer one
  fbPath=d.path; $('fb-path').textContent=d.path; if($('f-path').value===typed) $('f-path').value=d.path;   // never overwrite what you typed meanwhile
  $('fb-up').disabled=!d.parent; $('fb-up').onclick=()=>fbLoad(d.parent);   // (this line was swallowed by the comment above since 17 Dec)
  const pl=$('fb-places'); clear(pl); for(const p of d.places){ const b=el('button','chip',p.split(/[\\/]/).pop()||p); b.onclick=()=>fbLoad(p); pl.append(b) }
  const box=$('fb-list'); clear(box); if(!d.items.length) box.append(el('div','dim small','Empty folder.'));
  const join=n=>d.path+(d.path.endsWith(d.sep)?'':d.sep)+n;
  for(const it of d.items){ const r=el('div','fbrow'); const nm=el('button','fbname'+(it.dir?' dir':''),(it.dir?'📁 ':'')+it.name); nm.onclick=()=>it.dir?fbLoad(join(it.name)):runTool('app.open_path',{path:join(it.name)},$('f-out'));
    r.append(nm, el('span','dim small',it.dir?'':fmtSize(it.size)), el('span','dim small',new Date(it.mtime*1000).toLocaleDateString()));
    const act=(label,fn)=>{ const b=el('button','mini ghost',label); b.onclick=fn; r.append(b) };
    act('Rename',()=>{ const inp=el('input'); inp.value=it.name; nm.replaceWith(inp); inp.focus(); inp.select(); let done=false;
      const go=async()=>{ if(done) return; done=true; const v=inp.value.trim(); if(v&&v!==it.name){ await runTool('fs.move',{src:join(it.name),dst:join(v)},$('f-out')) } fbLoad(fbPath) };
      inp.addEventListener('keydown',e=>{ if(e.key==='Enter') go(); if(e.key==='Escape'){ done=true; fbLoad(fbPath) } }); inp.addEventListener('blur',go) });
    act('Copy',async()=>{ const dot=it.name.lastIndexOf('.'); const nn=(!it.dir&&dot>0)?it.name.slice(0,dot)+' (copy)'+it.name.slice(dot):it.name+' (copy)'; await runTool('fs.copy',{src:join(it.name),dst:join(nn)},$('f-out')); fbLoad(fbPath) });
    act('Move to…',()=>{ const inp=el('input'); inp.placeholder='Folder to move it into'; r.append(inp); inp.focus(); inp.addEventListener('keydown',async e=>{ if(e.key==='Enter'&&inp.value.trim()){ const t=inp.value.trim(); await runTool('fs.move',{src:join(it.name),dst:t+(t.endsWith(d.sep)?'':d.sep)+it.name},$('f-out')); fbLoad(fbPath) } }) });
    act(fbArm===it.name?'Really delete?':'Delete',async()=>{ if(fbArm!==it.name){ fbArm=it.name; fbLoad(fbPath); setTimeout(()=>{ if(fbArm===it.name){ fbArm=''; fbLoad(fbPath) } },3500); return } fbArm=''; await runTool('fs.delete',{path:join(it.name)},$('f-out')); fbLoad(fbPath) });
    box.append(r) } }
$('fb-new').onclick=()=>{ const r=el('div','fbrow'); const inp=el('input'); inp.placeholder='New folder name'; r.append(inp); $('fb-list').prepend(r); inp.focus();
  inp.addEventListener('keydown',async e=>{ if(e.key==='Enter'&&inp.value.trim()){ await runTool('fs.mkdir',{path:fbPath+(fbPath.endsWith('\\')||fbPath.endsWith('/')?'':'/')+inp.value.trim()},$('f-out')); fbLoad(fbPath) } if(e.key==='Escape') fbLoad(fbPath) }) };
$('f-list').onclick=()=>fbLoad($('f-path').value.trim());
$('f-path').addEventListener('keydown',e=>{ if(e.key==='Enter') fbLoad($('f-path').value.trim()) });
document.querySelector('[data-tab=files]').addEventListener('click',()=>{ if(!fbPath && !fbSeq) fbLoad('') });   // not if you already asked for a folder


/* Pakman desktop control: live screenshots are explicitly enabled and only polled while the Screen Control tab is visible. */
let screenLive=false, screenTimer=null;
function refreshScreenPreview(){
  const img=$('screen-preview'), status=$('screen-view-status');
  if(!img) return;
  img.onload=()=>{ if(status) status.textContent='Desktop captured locally · '+new Date().toLocaleTimeString() };
  img.onerror=()=>{ if(status) status.textContent='Could not capture the desktop. Check the Windows desktop session.' };
  img.src='/api/app/screen.png?t='+Date.now();
}
$('screen-refresh').onclick=refreshScreenPreview;
$('screen-live').onclick=()=>{
  screenLive=!screenLive;
  $('screen-live').textContent=screenLive?'Pause live view':'Start live view';
  $('screen-view-status').textContent=screenLive?'Live preview enabled; captures pause when you leave this page.':'Live view is off.';
  if(screenLive){
    refreshScreenPreview();
    if(screenTimer) clearInterval(screenTimer);
    screenTimer=setInterval(()=>{
      if(screenLive && $('tab-screen').classList.contains('on')) refreshScreenPreview();
    },1800);
  }else if(screenTimer){
    clearInterval(screenTimer); screenTimer=null;
  }
};
$('screen-start').onclick=async()=>{
  const goal=$('screen-goal').value.trim();
  if(!goal){ $('screen-task-status').textContent='Describe the desktop task first.'; return }
  $('screen-start').disabled=true;
  $('screen-task-status').textContent='Sending the task to Pakman…';
  try{
    await post('/api/app/screen-control',{goal});
    $('screen-task-status').textContent='Task started. Approve the Screen Operator request in Pakman when it appears.';
  }catch(e){ $('screen-task-status').textContent=e.message }
  finally{ $('screen-start').disabled=false }
};
$('screen-goal').addEventListener('keydown',e=>{
  if(e.key==='Enter'&&!e.shiftKey){ e.preventDefault(); $('screen-start').click() }
});
$('screen-stop').onclick=async()=>{
  try{ await post('/api/app/stop',{}); $('screen-task-status').textContent='Stop requested. Pakman is cancelling active work.' }
  catch(e){ $('screen-task-status').textContent=e.message }
};

/* Quick controls use the same tool registry, Guardian and approval broker as Pakman's chat. */
async function screenQuick(tool,args={}){
  const out=$('screen-quick-status');
  out.textContent='Running '+tool+'…';
  try{
    const r=await post('/api/app/tool',{tool,args});
    out.textContent=(r.ok?'Done: ':'Blocked or failed: ')+(r.output||'');
  }catch(e){ out.textContent=e.message }
}
$('screen-open-app').onclick=()=>{
  const name=$('screen-app-name').value.trim(); if(name) screenQuick('app.open',{name});
};
$('screen-app-name').addEventListener('keydown',e=>{ if(e.key==='Enter') $('screen-open-app').click() });
$('screen-open-url').onclick=()=>{
  let url=$('screen-url').value.trim(); if(!url) return;
  if(!/^https?:\/\//i.test(url)) url='https://'+url;
  screenQuick('browser.open',{url});
};
$('screen-url').addEventListener('keydown',e=>{ if(e.key==='Enter') $('screen-open-url').click() });
$('screen-settings-open').onclick=()=>screenQuick('system.settings',{page:$('screen-settings-page').value});
$('screen-window-apply').onclick=()=>screenQuick('window.arrange',{action:$('screen-window-action').value,title:$('screen-window-title').value.trim()});
document.querySelectorAll('[data-screen-media]').forEach(b=>b.onclick=()=>screenQuick('media.control',{action:b.dataset.screenMedia}));
document.querySelectorAll('[data-screen-volume]').forEach(b=>b.onclick=()=>screenQuick('system.volume',{action:b.dataset.screenVolume}));
$('screen-now-playing').onclick=()=>screenQuick('media.now',{});

document.querySelectorAll('[data-screen-system]').forEach(b=>b.onclick=()=>screenQuick('system.'+b.dataset.screenSystem,{state:b.dataset.screenValue}));
$('screen-theme-toggle').onclick=()=>screenQuick('system.theme',{mode:'toggle'});
$('screen-brightness-set').onclick=()=>{
  const level=Math.max(1,Math.min(100,Number($('screen-brightness-level').value)||60));
  screenQuick('system.brightness',{action:'set',level});
};
$('screen-windows-list').onclick=()=>screenQuick('app.windows',{});

$('screen-music-play').onclick=async()=>{
  const q=$('screen-music-query').value.trim(); if(!q) return;
  $('screen-quick-status').textContent='Asking Pakman to find and play '+q+'…';
  try{
    await post('/api/app/send',{text:'Find and play the song "'+q+'". Use Spotify if available, otherwise YouTube Music. Verify the artist and track before starting playback.'});
    $('screen-quick-status').textContent='Music task sent to Pakman. Approve desktop control when requested.';
  }catch(e){ $('screen-quick-status').textContent=e.message }
};
showTab('pakman'); $('jv-ask').focus();

// ---- operator missions and standing agents (Agents page). Every button calls a real runtime action; text via textContent only.
async function loadOps(){
  let d; try{ d=await api('/api/app/opmissions') }catch(e){ return }
  const box=$('op-list'); clear(box);
  if(!d.missions.length) box.append(el('div','dim small','No operator missions yet.'));
  for(const m of d.missions){
    const card=el('div','secrow'); const t=el('div');
    t.append(el('div',null,'#'+m.id+' ['+m.status+'] '+m.objective), el('div','dim small',m.specialist+' · '+m.actions_used+'/'+(m.budget.max_actions||'?')+' actions'+(m.model_used?' · '+m.model_used.calls+'/'+(m.budget.max_model_calls||'∞')+' AI calls'+(m.model_used.cost?' ($'+m.model_used.cost.toFixed(4)+')':''):'')+(m.note?' · '+m.note:'')));
    for(const s of m.steps){
      const row=el('div','small'); const v=s.verification?(' · '+s.verification.status):'';
      row.append(el('span',null,s.idx+'. ['+s.status+v+'] '+s.label+(s.error?' - '+s.error:'')));
      if(s.recovery){
        row.append(el('div','dim small', 'Recovery: '+s.recovery.summary+' '+s.recovery.next_step));
      }
      if(s.status==='awaiting_approval'){
        const ok=el('button','mini primary','Approve'); ok.onclick=async()=>{ try{ toast((await post('/api/app/opact',{action:'approve',id:m.id,step:s.idx})).message) }catch(e){ toast(e.message) } loadOps() };
        const no=el('button','mini ghost','Reject'); no.onclick=async()=>{ try{ toast((await post('/api/app/opact',{action:'reject',id:m.id,step:s.idx})).message) }catch(e){ toast(e.message) } loadOps() };
        row.append(ok,no) }
      if(s.status==='needs_answer' && s.question){
        (s.question.labels||[]).forEach((lab,i)=>{ const b=el('button','mini','Use '+lab); b.onclick=async()=>{ try{ toast((await post('/api/app/opact',{action:'answer',id:m.id,step:s.idx,choice:String(i+1)})).message) }catch(e){ toast(e.message) } loadOps() }; row.append(b) }) }
      if(s.status==='uncertain'){
        for(const how of ['done','retry','skip']){ const b=el('button','mini ghost','It '+(how==='done'?'happened':how==='retry'?'didn\'t happen: retry':'skip')); b.onclick=async()=>{ try{ toast((await post('/api/app/opact',{action:'resolve',id:m.id,step:s.idx,how})).message) }catch(e){ toast(e.message) } loadOps() }; row.append(b) } }
      if(s.status==='pending'||s.status==='awaiting_approval'){
        const pick=el('select','mini'); pick.setAttribute('aria-label','Reassign step '+s.idx+' to a specialist'); const first=el('option',null,'Reassign to…'); first.value=''; pick.append(first);
        for(const [id,label] of [['software_engineer','Software Engineer'],['research_agent','Research Agent'],['windows_operator','Windows Operator'],['intelligence_analyst','Intelligence Analyst'],['verification_agent','Verification Agent'],['memory_context','Memory & Context']]){ const o=el('option',null,label); o.value=id; pick.append(o) }
        const move=el('button','mini ghost','Reassign'); move.onclick=async()=>{ if(!pick.value){ toast('Choose a specialist first.'); return } move.disabled=true; try{ const q=await post('/api/app/opact',{action:'reassign',id:m.id,step:s.idx,agent:pick.value}); toast(q.message) }catch(e){ toast(e.message) } loadOps() };
        row.append(pick,move)
      }
      t.append(row) }
    card.append(t);
    const tr=el('details','optrace'); tr.dataset.mission=String(m.id); tr.append(el('summary','dim small','Action trace'));
    tr.addEventListener('toggle',async()=>{ if(!tr.open||tr.dataset.loaded) return; tr.dataset.loaded='1';
      try{ const q=await post('/api/app/opact',{action:'trace',id:m.id}); for(const x of q.trace){ tr.append(el('div','small mono',new Date(x.ts*1000).toLocaleTimeString()+'  '+(x.step?('step '+x.step+'  '):'')+x.what)) } if(!q.trace.length) tr.append(el('div','dim small','Nothing recorded yet.')) }catch(e){ tr.append(el('div','warn small',e.message)) } });
    card.append(tr);
    // blueprint 515: a timeline of when each step ran (from the journal); bar text says the same thing for screen readers
    const tl=el('details','optimeline'); tl.dataset.mission=String(m.id); tl.append(el('summary','dim small','Timeline'));
    tl.addEventListener('toggle',async()=>{ if(!tl.open||tl.dataset.loaded) return; tl.dataset.loaded='1';
      try{ const q=(await post('/api/app/opact',{action:'timeline',id:m.id})).timeline; const now=Date.now()/1000;
        const ran=q.steps.filter(x=>x.start!=null); if(!ran.length){ tl.append(el('div','dim small','No step has started yet.')); return }
        const t0=Math.min(...ran.map(x=>x.start)); const t1=Math.max(...ran.map(x=>x.end!=null?x.end:now), t0+0.001); const span=t1-t0;
        tl.append(el('div','dim small','From '+new Date(t0*1000).toLocaleTimeString()+' to '+new Date(t1*1000).toLocaleTimeString()+' ('+span.toFixed(1)+' s)'));
        for(const x of q.steps){ const row=el('div','tl-row'); row.append(el('span','tl-name small','step '+x.step));
          const lane=el('div','tl-lane'); const secs=x.start==null?null:((x.end!=null?x.end:now)-x.start);
          const words=x.start==null?('step '+x.step+': '+x.status+', not started'):('step '+x.step+': '+x.status+', '+secs.toFixed(1)+' s'+(x.end==null?' so far':''));
          if(x.start!=null){ const bar=el('div','tl-bar tl-'+x.status); bar.style.left=(100*(x.start-t0)/span)+'%'; bar.style.width=Math.max(1,100*secs/span)+'%'; bar.title=words+' - '+x.label; lane.append(bar) }
          lane.setAttribute('role','img'); lane.setAttribute('aria-label',words+' - '+x.label);
          row.append(lane, el('span','tl-words small dim',words.replace(/^step \d+: /,''))); tl.append(row) }
      }catch(e){ tl.append(el('div','warn small',e.message)) } });
    card.append(tl);
    if(['queued','running','verifying','awaiting_approval','paused','blocked','drafted'].includes(m.status)){ const c=el('button','mini ghost','Cancel'); c.onclick=async()=>{ try{ toast((await post('/api/app/opact',{action:'cancel',id:m.id})).message) }catch(e){ toast(e.message) } loadOps() }; card.append(c) }
    if(m.status==='paused'){ const r=el('button','mini','Resume'); r.onclick=async()=>{ try{ toast((await post('/api/app/opact',{action:'resume',id:m.id})).message) }catch(e){ toast(e.message) } loadOps() }; card.append(r) }
    if(m.status==='failed'||m.status==='partial'){ const r=el('button','mini primary','Retry unfinished steps'); r.onclick=async()=>{ r.disabled=true; try{ const q=await post('/api/app/opact',{action:'retry',id:m.id}); toast(q.message); }catch(e){ toast(e.message) } loadOps() }; card.append(r) }
    box.append(card) }
  const ab=$('sa-list'); clear(ab);
  if(!d.agents.length) ab.append(el('div','dim small','No standing agents yet.'));
  for(const a of d.agents){
    const row=el('div','secrow'); const t=el('div'); const trig=a.triggers.map(x=>x.schedule||('on '+x.event)).join(', ');
    const last=a.last_run?(' · last: '+a.last_run.outcome+(a.last_run.mission_id?' (#'+a.last_run.mission_id+')':'')):'';
    t.append(el('div',null,a.name+' ['+a.state+'] · '+a.specialist), el('div','dim small',a.purpose+' · '+trig+' · '+a.runs_today+' run(s) today'+last));
    row.append(t);
    const acts=a.state==='on'?[['pause','Pause'],['run','Run now']]:[['on','Turn on']];
    for(const [act,label] of acts.concat([['disabled','Disable'],['delete','Delete']])){ if(act==='disabled'&&a.state==='disabled') continue;
      const b=el('button','mini ghost',label); b.onclick=async()=>{ if(act==='delete'&&b.dataset.sure!=='1'){ b.dataset.sure='1'; b.textContent='Really delete?'; return } try{ toast((await post('/api/app/opact',{action:'agent_'+act,agent:a.id})).message) }catch(e){ toast(e.message) } loadOps() }; row.append(b) }
    ab.append(row) }
}
$('sa-add').onclick=async()=>{ try{ const r=await post('/api/app/opact',{action:'agent_create',name:$('sa-name').value.trim(),purpose:$('sa-purpose').value.trim(),trigger:$('sa-trigger').value.trim(),task:$('sa-task').value.trim(),specialist:$('sa-spec').value});
  $('sa-msg').textContent=r.message; for(const k of ['sa-name','sa-purpose','sa-trigger','sa-task']) $(k).value='' }catch(e){ $('sa-msg').textContent=e.message } loadOps() };
document.querySelector('[data-tab=agents]').addEventListener('click',loadOps);
$('ag-refresh').addEventListener('click',loadOps);

$('mem-export').onclick=async()=>{ try{ const r=await post('/api/app/memory',{action:'export'}); $('mem-exported').textContent='Saved '+r.count+' memories to '+r.path }catch(e){ toast(e.message) } };

// ---- Agent Control Center: one card per specialist from /api/app/agentcenter (real mission records only)
function tcAgo(s){ s=Math.max(0,Math.round(s)); return s<60?s+' s':s<3600?Math.round(s/60)+' min':Math.round(s/3600)+' h' }
async function tcAct(action,id){ try{ const r=await post('/api/app/opact',{action,id:String(id)}); if(r&&r.message) toast(r.message) }catch(e){ toast(e.message) } loadTeam() }
async function loadTeam(){ let d; try{ d=await api('/api/app/agentcenter') }catch(e){ return }
  $('tc-estop').hidden=!d.estop; const box=$('tc-cards'); clear(box);
  for(const a of d.agents){ const c=el('div','card tc-card tc-'+a.state.replace(/[^a-z]+/g,'-'));
    const head=el('div','pjhead'); head.append(el('h3',null,a.name), el('span','tc-state',a.state)); c.append(head, el('div','dim small',a.purpose));
    if(a.now){ const n=el('div','tc-now'); n.append(el('div',null,'Now: '+a.now.text), el('div','dim small','mission #'+a.now.mission+(a.now.step?' step '+a.now.step:'')+' · '+a.now.status+' for '+tcAgo(a.now.for_secs)));
      const r=el('div','row'); const p=el('button','mini ghost','Pause mission #'+a.now.mission), s=el('button','mini ghost','Stop mission #'+a.now.mission);
      p.onclick=()=>tcAct('pause',a.now.mission); s.onclick=()=>tcAct('cancel',a.now.mission); r.append(p,s); n.append(r); c.append(n) }
    for(const w of a.waiting){ const x=el('div','warn small','Waiting for your OK: '+w.text+' (mission #'+w.mission+' step '+w.step+')'); c.append(x);
      const r=el('div','row'); const ok=el('button','mini','Approve'), no=el('button','mini ghost','Reject');
      ok.onclick=async()=>{ try{ const q=await post('/api/app/opact',{action:'approve',id:String(w.mission),step:String(w.step)}); toast(q.message) }catch(e){ toast(e.message) } loadTeam() };
      no.onclick=async()=>{ try{ const q=await post('/api/app/opact',{action:'reject',id:String(w.mission),step:String(w.step)}); toast(q.message) }catch(e){ toast(e.message) } loadTeam() };
      r.append(ok,no); c.append(r) }
    if(a.now && a.now.depends_on && a.now.depends_on.length) c.append(el('div','dim small','Uses results of step(s) '+a.now.depends_on.join(', ')));
    c.append(el('div','dim small','AI: '+a.model+(a.last_model?' · last answered by '+a.last_model:'')));
    if(a.model_steps_per_task) c.append(el('div','dim small','Model turns per delegated task: '+a.model_steps_per_task));
    for(const r of a.reviews||[]) c.append(el('div','small','Review #'+r.review+' asked by '+r.from.replace(/_/g,' ')+' (mission #'+r.mission+', '+r.status+')'));
    for(const r of a.verdicts||[]) c.append(el('div','dim small','Review #'+r.review+' for '+r.for.replace(/_/g,' ')+': '+r.verdict.replace(/_/g,' ')+(r.correction?' (correction '+r.correction+')':'')+' · mission #'+r.mission));
    if((a.published||[]).length){ const p=el('div','small'); p.append(el('div',null,'Published:'));
      for(const x of a.published) p.append(el('div','dim small','• '+x.name+' v'+x.version+' (mission #'+x.mission+' step '+x.step+', sha256 '+x.sha256+'…, '+x.verification+(x.status!=='published'?', '+x.status:'')+')'));
      c.append(p) }
    if(a.consumed_24h) c.append(el('div','dim small','Used '+a.consumed_24h+' deliverable(s) from other agents in 24 h (each hash-checked)'));
    if(a.error) c.append(el('div','warn small','Last problem (mission #'+a.error.mission+' step '+a.error.step+'): '+a.error.text));
    const stats=[]; if(a.queued) stats.push(a.queued+' queued'); stats.push('last 24 h: '+a.done_24h+' done, '+a.verified_24h+' independently verified, '+a.failed_24h+' failed, '+(a.actions_24h||0)+' action'+((a.actions_24h||0)===1?'':'s')+', '+tcAgo(a.secs_24h)+' working');
    if(a.standing) stats.push(a.standing+' standing agent(s) on'); stats.push('cost: '+a.cost); c.append(el('div','dim small',stats.join(' · ')));
    if(a.last) c.append(el('div','small','Last: '+a.last.text+' - '+a.last.status+' ('+a.last.verified+(a.last.evidence?': '+a.last.evidence:'')+')'));
    box.append(c) }
  const bd=$('tc-board'); clear(bd); if(!d.active_missions.length) bd.append(el('div','dim','No mission is running.'));
  for(const m of d.active_missions){ bd.append(el('div',null,'Mission #'+m.id+' ['+m.status+'] '+m.objective));
    for(const s of m.steps||[]) bd.append(el('div','dim small','  '+s.step+'. '+s.owner.replace(/_/g,' ')+' - '+s.status+(s.depends_on.length?' · after step '+s.depends_on.join(', '):'')+(s.waiting_on.length?' (waiting for '+s.waiting_on.join(', ')+')':'')+' · '+s.text)) }
  const f=$('tc-feed'); clear(f); if(!d.feed.length) f.append(el('div','dim','No mission activity yet.'));
  for(const e of d.feed) f.append(el('div','small',fmtTime(e.ts)+' · mission #'+e.mission+' · '+e.event)) }
document.querySelector('[data-tab=team]').addEventListener('click',loadTeam);
setInterval(()=>{ const p=$('tab-team'); if(p && p.classList.contains('on')) loadTeam() },2000);

// ---- Windows checkup (System page): read-only tools, output shown as plain text (textContent)
for(const b of document.querySelectorAll('#wc-card button[data-tool]')) b.addEventListener('click',async()=>{
  const all=document.querySelectorAll('#wc-card button[data-tool]'); for(const x of all) x.disabled=true; $('wc-prog').textContent='Checking…';
  try{ const r=await post('/api/app/tool',{tool:b.dataset.tool,args:{}}); $('wc-out').textContent=r.output||'' }catch(e){ $('wc-out').textContent=e.message }
  for(const x of all) x.disabled=false; $('wc-prog').textContent='' });

// ---- Startup apps (System page): list from /api/app/startup; switching goes through the startup.set tool (Guardian asks first)
async function suLoad(){ let d; try{ d=await api('/api/app/startup') }catch(e){ return } const box=$('su-list'); clear(box);
  if(d.error){ box.append(el('div','dim',d.error)); return } if(!d.items.length) box.append(el('div','dim','Nothing starts when you sign in.'));
  for(const it of d.items){ const row=el('div','check-row'); row.append(el('div','dot '+(it.enabled?'ok':'')));
    const t=el('div',null); t.append(el('div',null,it.name+(it.enabled?'':' (off)')), el('div','dim small',it.where+' · '+it.command)); row.append(t);
    if(it.changeable){ const b=el('button','mini ghost',it.enabled?'Turn off':'Turn on');
      b.onclick=async()=>{ b.disabled=true; try{ const r=await post('/api/app/tool',{tool:'startup.set',args:{name:it.id,enabled:String(!it.enabled)}}); toast(r.output) }catch(e){ toast(e.message) } suLoad() };
      row.append(b) } else row.append(el('span','dim small','needs administrator'));
    box.append(row) } }
